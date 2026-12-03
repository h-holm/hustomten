#!/usr/bin/env python3
"""Minimal Wyoming speech-to-text client (stdlib only).

Usage: stt-test.py [--host H] [--port P] [--language en] file.wav [file.wav ...]

Each WAV must be 16-bit PCM. Prints the transcript and the time from
audio-stop to transcript (the latency Home Assistant would see).
"""
import argparse
import json
import socket
import time
import wave

CHUNK_SAMPLES = 1024


def send_event(sock, event_type, data=None, payload=b""):
    header = {"type": event_type}
    data_bytes = b""
    if data:
        data_bytes = json.dumps(data).encode()
        header["data_length"] = len(data_bytes)
    if payload:
        header["payload_length"] = len(payload)
    sock.sendall(json.dumps(header).encode() + b"\n" + data_bytes + payload)


def read_event(sock_file):
    line = sock_file.readline()
    if not line:
        raise ConnectionError("server closed the connection")
    header = json.loads(line)
    data = header.get("data") or {}
    if header.get("data_length"):
        data.update(json.loads(sock_file.read(header["data_length"])))
    if header.get("payload_length"):
        sock_file.read(header["payload_length"])
    return header["type"], data


def transcribe(host, port, language, path):
    with wave.open(path, "rb") as wav:
        rate, width, channels = wav.getframerate(), wav.getsampwidth(), wav.getnchannels()
        frames = wav.readframes(wav.getnframes())
        duration = wav.getnframes() / rate
    fmt = {"rate": rate, "width": width, "channels": channels}
    with socket.create_connection((host, port), timeout=60) as sock:
        sock_file = sock.makefile("rb")
        send_event(sock, "transcribe", {"language": language})
        send_event(sock, "audio-start", fmt)
        step = CHUNK_SAMPLES * width * channels
        for i in range(0, len(frames), step):
            send_event(sock, "audio-chunk", fmt, frames[i : i + step])
        send_event(sock, "audio-stop")
        start = time.perf_counter()
        while True:
            event_type, data = read_event(sock_file)
            if event_type == "transcript":
                return data.get("text", ""), time.perf_counter() - start, duration


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=10300)
    parser.add_argument("--language", default="en")
    parser.add_argument("files", nargs="+")
    args = parser.parse_args()
    for path in args.files:
        text, latency, duration = transcribe(args.host, args.port, args.language, path)
        print(f"{latency:6.3f}s  ({duration:4.1f}s audio)  {path}\n         -> {text!r}")


if __name__ == "__main__":
    main()
