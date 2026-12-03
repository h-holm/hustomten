#!/usr/bin/env python3
"""Minimal Wyoming text-to-speech client (stdlib only).

Usage: tts-test.py [--host H] [--port P] [--voice V] --out out.wav "text to speak"

Saves the synthesized audio as a WAV and prints time to first audio and total time.
"""
import argparse
import importlib.util
import socket
import time
import wave
from pathlib import Path

# Reuse the event helpers from stt-test.py (same directory).
_spec = importlib.util.spec_from_file_location("stt_test", Path(__file__).with_name("stt-test.py"))
_stt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_stt)
send_event = _stt.send_event


def read_event_with_payload(sock_file):
    import json

    line = sock_file.readline()
    if not line:
        raise ConnectionError("server closed the connection")
    header = json.loads(line)
    data = header.get("data") or {}
    if header.get("data_length"):
        data.update(json.loads(sock_file.read(header["data_length"])))
    payload = sock_file.read(header["payload_length"]) if header.get("payload_length") else b""
    return header["type"], data, payload


def synthesize(host, port, voice, text, out_path):
    audio, fmt, first = bytearray(), None, None
    start = time.perf_counter()
    with socket.create_connection((host, port), timeout=60) as sock:
        sock_file = sock.makefile("rb")
        send_event(sock, "synthesize", {"text": text, "voice": {"name": voice}})
        while True:
            event_type, data, payload = read_event_with_payload(sock_file)
            if event_type == "audio-start":
                fmt = data
            elif event_type == "audio-chunk":
                fmt = fmt or data
                if first is None:
                    first = time.perf_counter() - start
                audio += payload
            elif event_type == "audio-stop":
                break
    total = time.perf_counter() - start
    with wave.open(out_path, "wb") as wav:
        wav.setnchannels(fmt["channels"])
        wav.setsampwidth(fmt["width"])
        wav.setframerate(fmt["rate"])
        wav.writeframes(bytes(audio))
    duration = len(audio) / (fmt["rate"] * fmt["width"] * fmt["channels"])
    return first, total, duration


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=10200)
    parser.add_argument("--voice", default="en_GB-alan-medium")
    parser.add_argument("--out", required=True)
    parser.add_argument("text")
    args = parser.parse_args()
    first, total, duration = synthesize(args.host, args.port, args.voice, args.text, args.out)
    print(f"first audio {first:.3f}s, total {total:.3f}s, {duration:.1f}s of speech -> {args.out}")


if __name__ == "__main__":
    main()
