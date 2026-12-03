#!/usr/bin/env python3
"""Run a WAV file through a Home Assistant Assist pipeline (STT -> intent -> TTS)
and print each stage with timings.

Usage: pipeline-test.py [--pipeline ID] [--device ID] [--save-audio out.mp3] file.wav [file.wav ...]
Without --pipeline, the preferred pipeline is used. Without --device, the run comes
from the microphone the watchdog warms up for (WARM_UP_DEVICE in .env), so the LLM
sees the same prompt as for a real voice question; --device "" runs without a device.
"""
import argparse
import importlib.util
import os
import urllib.request
from datetime import datetime
from pathlib import Path


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ha_ws = _load("ha_ws", "ha-ws.py")
WARM_UP_DEVICE = _load("ollama_watchdog", "ollama-watchdog.py").env_setting("WARM_UP_DEVICE")


def summarize(events):
    start = None
    tts_url = None
    for event in events:
        stamp = datetime.fromisoformat(event["timestamp"])
        start = start or stamp
        data = event.get("data") or {}
        info = ""
        if event["type"] == "stt-end":
            info = repr(data["stt_output"]["text"])
        elif event["type"] == "intent-end":
            response = data["intent_output"]["response"]
            speech = response["speech"]["plain"]["speech"]
            info = f"local={data.get('processed_locally')} {speech!r}"
        elif event["type"] == "tts-end":
            tts_url = data["tts_output"].get("url")
            info = "audio ready"
        elif event["type"] == "error":
            info = f"{data.get('code')}: {data.get('message')}"
        print(f"  {(stamp - start).total_seconds():6.3f}s  {event['type']:<12} {info}")
    return tts_url


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pipeline")
    parser.add_argument("--device", default=WARM_UP_DEVICE)
    parser.add_argument("--save-audio")
    parser.add_argument("files", nargs="+")
    args = parser.parse_args()
    ws = ha_ws.connect()
    for msg_id, path in enumerate(args.files, start=1):
        command = {
            "type": "assist_pipeline/run",
            "start_stage": "stt",
            "end_stage": "tts",
            "input": {"sample_rate": 16000},
        }
        if args.pipeline:
            command["pipeline"] = args.pipeline
        if args.device:
            command["device_id"] = args.device
        print(path)
        replies = ha_ws.run(ws, msg_id, command, audio=path)
        events = [r["event"] for r in replies if r.get("type") == "event"]
        tts_url = summarize(events)
        if args.save_audio and tts_url:
            base = os.environ.get("HA_URL", "http://127.0.0.1:8123")
            urllib.request.urlretrieve(base + tts_url, args.save_audio)
            print(f"  reply audio saved to {args.save_audio}")


if __name__ == "__main__":
    main()
