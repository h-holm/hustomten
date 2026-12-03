#!/usr/bin/env python3
"""Send text questions to a Home Assistant conversation agent and time the answers.

Usage: ask.py [--agent conversation.ollama_qwen3_5] [--pipeline] [--device ID] "question" ["question" ...]
  --pipeline  go through the preferred Assist pipeline's agent instead of a fixed agent
              (honours "prefer handling commands locally")
  --device    ask as this Home Assistant device; default: the microphone the watchdog
              warms up for (WARM_UP_DEVICE in .env), so the LLM sees the same prompt as
              for a real voice question. --device "" asks without a device.
"""
import argparse
import importlib.util
import time
from pathlib import Path


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ha_api = _load("ha_api", "ha-api.py")
WARM_UP_DEVICE = _load("ollama_watchdog", "ollama-watchdog.py").env_setting("WARM_UP_DEVICE")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--agent", default="conversation.ollama_qwen3_5")
    parser.add_argument("--pipeline", action="store_true")
    parser.add_argument("--device", default=WARM_UP_DEVICE)
    parser.add_argument("questions", nargs="+")
    args = parser.parse_args()
    for question in args.questions:
        body = {"text": question, "language": "en"}
        if not args.pipeline:
            body["agent_id"] = args.agent
        if args.device:
            body["device_id"] = args.device
        start = time.perf_counter()
        result = ha_api.call("POST", "/api/conversation/process", body)
        elapsed = time.perf_counter() - start
        response = result.get("response", {}) if isinstance(result, dict) else {}
        speech = response.get("speech", {}).get("plain", {}).get("speech")
        print(f"{elapsed:5.1f}s  Q: {question}")
        print(f"       A: {speech!r}  [{response.get('response_type')}]")


if __name__ == "__main__":
    main()
