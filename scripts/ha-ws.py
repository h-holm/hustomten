#!/usr/bin/env python3
"""Minimal Home Assistant WebSocket API client (stdlib only). Token from ../.ha-token.

Usage: ha-ws.py [--audio file.wav] '{"type": "assist_pipeline/pipeline/list"}' ['{...}' ...]
Each argument is one command (without "id"); results are printed as JSON.
Commands that stream events (e.g. assist_pipeline/run) print every event until
"run-end" arrives. With --audio, a 16 kHz mono WAV is streamed to the STT stage
of an assist_pipeline/run that starts at "stt".
Env: HA_URL (default http://127.0.0.1:8123)
"""
import base64
import json
import os
import socket
import struct
import sys
import urllib.parse
import wave
from pathlib import Path

TOKEN_FILE = Path(__file__).resolve().parent.parent / ".ha-token"


class WebSocket:
    def __init__(self, url):
        parts = urllib.parse.urlparse(url)
        self.sock = socket.create_connection((parts.hostname, parts.port or 80), timeout=120)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(
            (
                f"GET /api/websocket HTTP/1.1\r\nHost: {parts.netloc}\r\n"
                "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode()
        )
        response = b""
        while b"\r\n\r\n" not in response:
            response += self.sock.recv(1024)
        if b" 101 " not in response.split(b"\r\n", 1)[0]:
            raise ConnectionError(response.split(b"\r\n", 1)[0].decode())
        self.buffer = response.split(b"\r\n\r\n", 1)[1]

    def _read(self, n):
        while len(self.buffer) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("connection closed")
            self.buffer += chunk
        data, self.buffer = self.buffer[:n], self.buffer[n:]
        return data

    def send(self, obj):
        self._send_frame(json.dumps(obj).encode(), opcode=0x1)

    def send_binary(self, payload):
        self._send_frame(payload, opcode=0x2)

    def _send_frame(self, payload, opcode):
        header = bytearray([0x80 | opcode])  # FIN + opcode
        if len(payload) < 126:
            header.append(0x80 | len(payload))
        elif len(payload) < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", len(payload))
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", len(payload))
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + mask + masked)

    def recv(self):
        message = b""
        while True:
            b1, b2 = self._read(2)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read(8))[0]
            data = self._read(length)
            opcode = b1 & 0x0F
            if opcode == 0x8:
                raise ConnectionError("server closed the connection")
            if opcode in (0x9, 0xA):  # ping/pong: ignore
                continue
            message += data
            if b1 & 0x80:
                return json.loads(message)


def connect():
    url = os.environ.get("HA_URL", "http://127.0.0.1:8123")
    ws = WebSocket(url)
    ws.recv()  # auth_required
    ws.send({"type": "auth", "access_token": TOKEN_FILE.read_text().strip()})
    reply = ws.recv()
    if reply.get("type") != "auth_ok":
        raise PermissionError(reply)
    return ws


def stream_wav(ws, handler_id, path):
    """Send a 16 kHz mono 16-bit WAV to an assist pipeline's STT stage."""
    with wave.open(path, "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
            raise ValueError(f"{path} must be 16 kHz mono 16-bit")
        frames = wav.readframes(wav.getnframes())
    prefix = bytes([handler_id])
    for i in range(0, len(frames), 2048):
        ws.send_binary(prefix + frames[i : i + 2048])
    ws.send_binary(prefix)  # empty chunk = end of audio


def run(ws, msg_id, command, audio=None):
    ws.send({"id": msg_id, **command})
    results = []
    while True:
        reply = ws.recv()
        if reply.get("id") != msg_id:
            continue
        results.append(reply)
        event = reply.get("event") or {}
        if audio and event.get("type") == "run-start":
            stream_wav(ws, event["data"]["runner_data"]["stt_binary_handler_id"], audio)
        if reply.get("type") == "result" and not (
            reply.get("success") and command["type"] == "assist_pipeline/run"
        ):
            return results
        if reply.get("type") == "event" and reply["event"].get("type") in ("run-end", "error"):
            return results


def main():
    args = sys.argv[1:]
    audio = None
    if len(args) >= 2 and args[0] == "--audio":
        audio, args = args[1], args[2:]
    ws = connect()
    for msg_id, arg in enumerate(args, start=1):
        for reply in run(ws, msg_id, json.loads(arg), audio=audio):
            print(json.dumps(reply, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
