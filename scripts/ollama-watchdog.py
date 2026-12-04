#!/usr/bin/env python3
"""Keep the assistant's LLM loaded while bounding its memory, and report its health.

Ollama's MLX runner keeps a prompt cache that grows ~0.35 GiB per question and
is only freed by unloading the model (Ollama 0.40.16 has no setting to cap it).
Run every minute by the local.hustomten.ollama-watchdog LaunchAgent:

- no model loaded             -> load MODEL (e.g. after a reboot)
- MODEL over SOFT_BYTES and no chat request for SOFT_IDLE -> unload + reload
- MODEL over HARD_BYTES and no chat request for HARD_IDLE -> unload + reload
- MODEL over BASE_BYTES and no chat request for BASE_IDLE -> unload + reload
- MODEL over BASE_BYTES, macOS reports memory pressure and no chat request
  for PRESSURE_IDLE           -> unload + reload

- MODEL loaded by a runner that hasn't been warmed up yet -> warm it up

Idle time comes from the last POST "/api/chat" line in Ollama's log (that is
how Home Assistant talks to it). Needs Python 3.12 or later (Homebrew's).

Warm-up: the first questions after a load pay ~5-7 s to process Home Assistant's
~2,000-2,700-token system prompt. The MLX cache can only reuse that prompt from a
snapshot taken where two prompts diverge, so it takes two warm-up questions
through the HA agent whose texts differ from the first word on. After that a
new question costs only its own tokens (e.g. first weather question 7.1 s -> 2.5 s).

The prompt depends on the device that asks. Home Assistant adds seven timer
tools (~700 tokens) for a device that can run timers (the Companion app on a
phone that gets push notifications, Wyoming and VoIP satellites, ESPHome ones
that declare timers) and a "You are in area X" line for a device in an area.
So the warm-up asks as WARM_UP_DEVICE from the repo's .env, the device that
actually listens. A question from any other device, or from a script without
one, only reuses the first few hundred tokens and pays the rest.

Health check: every run ends by checking the whole assistant:
- Ollama answers, MODEL is loaded and its runner is warmed up;
- Home Assistant's API answers, with the token the warm-up uses;
- speech-to-text and Piper answer a Wyoming "describe" with their info (the
  probe their containers' own health checks use; a bare connect would succeed
  even when a server's event loop is stuck).
When all of that holds and HC_PING_URL is set in the repo's .env, it pings that
healthchecks.io check (no body). A run that finds a problem sends nothing, so
the check alerts once pings have been missing for its grace period, and short
gaps (a reload, an upgrade, the minutes after a login) stay quiet. The log gets
a "health: ..." line when the problems change, not every minute.
"""
import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

MODEL = os.environ.get("MODEL", "qwen3.5:4b")
NUM_CTX = 4096  # must match num_ctx of the Home Assistant agent, or Ollama reloads on its first request
BASE = "http://127.0.0.1:11434"
LOG = os.path.expanduser("~/Library/Logs/hustomten/ollama.log")
SOFT_BYTES, SOFT_IDLE = 5.5e9, 20 * 60  # the model loads at ~4.2 GB
HARD_BYTES, HARD_IDLE = 6.5e9, 60       # pressure turned yellow at ~7 GB
BASE_BYTES, BASE_IDLE = 4.8e9, 60 * 60  # back to the fresh ~4.4 GB after a long quiet spell
PRESSURE_IDLE = 60                      # same size, but macOS reports memory pressure
CHAT_LINE = re.compile(r'\[GIN\] (\d{4}/\d\d/\d\d - \d\d:\d\d:\d\d) \|.*POST\s+"/api/chat"')
RUNNER_LINE = re.compile(r'time=(\S+) .*msg="starting mlx runner subprocess" model=(\S+)')
AGENT = "conversation.ollama_qwen3_5"
WARM_UPS = ["Reply with OK.", "Say yes."]  # must differ from the first word on
STATE = Path.home() / "Library/Caches/hustomten/ollama-watchdog.json"
REPO = Path(__file__).resolve().parent.parent
HA = "http://127.0.0.1:8123"
TOKEN_FILE = REPO / ".ha-token"  # the same token ha-api.py uses
WYOMING = [("speech-to-text", 10300), ("text-to-speech", 10200)]  # see compose.yaml
ENV_FILE = REPO / ".env"  # this installation's settings, see .env.example; read on every run
HC_PING_URL = re.compile(r"https://[A-Za-z0-9.-]+/[A-Za-z0-9/_-]+")


def say(msg):
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def reason(exc):
    return str(exc) or type(exc).__name__  # e.g. a timeout's message can be empty


def load_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def save_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state))


def env_setting(name):
    """The value of the setting name in the repo's .env, or "" when it isn't set.
    The test scripts ask.py and pipeline-test.py read WARM_UP_DEVICE with it too."""
    try:
        lines = ENV_FILE.read_text().splitlines()
    except OSError:
        return ""
    for line in lines:
        key, sep, value = line.partition("=")
        if sep and key.strip() == name:
            return value.strip().strip("'\"")
    return ""


def api(path, body=None, timeout=10):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def loaded():
    return {m["name"]: m["size"] for m in api("/api/ps").get("models", [])}


def log_tail():
    try:
        with open(LOG, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 512 * 1024))
            return f.read().decode(errors="replace")
    except OSError:
        return ""


def seconds_since_last_chat(tail):
    """Seconds since the last chat request in Ollama's log, or None if none is found."""
    stamps = CHAT_LINE.findall(tail)
    if not stamps:
        return None
    last = datetime.strptime(stamps[-1], "%Y/%m/%d - %H:%M:%S")
    return (datetime.now() - last).total_seconds()


def last_runner_start(tail):
    """Log timestamp of the newest runner start for MODEL, or None."""
    starts = [t for t, m in RUNNER_LINE.findall(tail) if m == MODEL]
    return starts[-1] if starts else None


def warm_up_if_needed(tail, state):
    """Warm up a runner that hasn't been warmed up yet. Returns False if that failed."""
    started = last_runner_start(tail)
    if started is None or state.get("warmed_runner") == started:
        return True
    spec = importlib.util.spec_from_file_location("ha_api", Path(__file__).with_name("ha-api.py"))
    ha_api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ha_api)
    device = env_setting("WARM_UP_DEVICE")
    begin = time.monotonic()
    for text in WARM_UPS:
        body = {"text": text, "language": "en", "agent_id": AGENT}
        if device:
            body["device_id"] = device
        try:
            result = ha_api.call("POST", "/api/conversation/process", body)
        except OSError as exc:  # e.g. refused while Home Assistant starts after a login
            result = reason(exc)
        if not isinstance(result, dict) or result.get("response", {}).get("response_type") != "action_done":
            say(f"warm-up failed (Home Assistant not ready?): {str(result)[:200]}")
            return False  # try again next minute
    state["warmed_runner"] = started
    save_state(state)  # right away: a lost record would mean another warm-up next minute
    say(f"warmed up the runner started {started} in {time.monotonic() - begin:.1f} s, "
        f"{loaded().get(MODEL, 0) / 1e9:.1f} GB")
    return True


def load():
    api("/api/generate", {"model": MODEL, "keep_alive": -1, "options": {"num_ctx": NUM_CTX}}, timeout=120)


def memory_pressure():
    """macOS memory pressure level: 1 normal, 2 warning, 4 critical (1 if it can't be read)."""
    try:
        out = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
                             capture_output=True, text=True, timeout=5).stdout
        return int(out.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return 1


def should_reload(size, idle, pressure):
    if size > HARD_BYTES and idle >= HARD_IDLE:
        return True
    if size > SOFT_BYTES and idle >= SOFT_IDLE:
        return True
    if size > BASE_BYTES:
        return idle >= BASE_IDLE or (pressure > 1 and idle >= PRESSURE_IDLE)
    return False


def reload(size, idle, pressure=1):
    say(f"reloading {MODEL}: {size / 1e9:.1f} GB, idle {idle / 60:.0f} min, memory pressure {pressure}")
    api("/api/generate", {"model": MODEL, "keep_alive": 0}, timeout=60)
    for _ in range(30):
        if MODEL not in loaded():
            break
        time.sleep(1)
    load()
    say(f"reloaded {MODEL}: {loaded().get(MODEL, 0) / 1e9:.1f} GB")


def watch_ollama(state):
    """The watchdog's round. Returns a problem, or None when MODEL is loaded and warmed up."""
    try:
        models = loaded()
    except OSError:
        return "Ollama does not answer"  # not up (yet); try again next minute
    if not models:
        say(f"no model loaded; loading {MODEL}")
        load()
    else:
        size = models.get(MODEL)
        if size is None:  # someone loaded another model on purpose; leave it alone
            return f"another model is loaded ({', '.join(models)})"
        idle = seconds_since_last_chat(log_tail())
        if idle is None:
            idle = BASE_IDLE  # no chat in the recent log: treat as idle
        pressure = memory_pressure()
        if should_reload(size, idle, pressure):
            reload(size, idle, pressure)
    if not warm_up_if_needed(log_tail(), state):
        return "the warm-up failed"
    return None


def check_home_assistant():
    req = urllib.request.Request(HA + "/api/",
                                 headers={"Authorization": "Bearer " + TOKEN_FILE.read_text().strip()})
    with urllib.request.urlopen(req, timeout=10) as resp:
        resp.read()


def check_wyoming(port):
    """Ask the Wyoming server on port for its info, as its container's health check does."""
    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        sock.sendall(b'{"type": "describe"}\n')
        with sock.makefile("rb") as answer:
            line = answer.readline(64 * 1024)
    if not line:
        raise ConnectionError("closed the connection without an answer")
    event = json.loads(line).get("type")
    if event != "info":
        raise ValueError(f"answered {event!r} instead of info")


def check_services():
    """Problems with the other parts of the assistant (an empty list when all answer)."""
    problems = []
    try:
        check_home_assistant()
    except (OSError, ValueError) as exc:
        problems.append(f"Home Assistant: {reason(exc)}")
    for name, port in WYOMING:
        try:
            check_wyoming(port)
        except (OSError, ValueError) as exc:
            problems.append(f"{name} (port {port}): {reason(exc)}")
    return problems


def ping(url):
    """Ping the healthchecks.io check (no body). Returns why that failed, or None."""
    if not HC_PING_URL.fullmatch(url):
        return "not sent: HC_PING_URL in .env is not an https:// ping address"
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            resp.read()
    except OSError as exc:  # the message never contains the address
        return f"not delivered ({reason(exc)})"
    return None


def main():
    state = load_state()
    before = dict(state)
    problems = [p for p in [watch_ollama(state)] if p] + check_services()
    problem = "; ".join(problems) or None
    if problem != state.get("problem"):
        say(f"health: {problem}" if problem else "health: all checks pass again")
        state["problem"] = problem
    url = env_setting("HC_PING_URL")  # empty = no ping
    if problem is None and url:
        # A failed ping isn't retried: noticing missing pings is healthchecks.io's job.
        failed = ping(url)
        if failed != state.get("ping_failed"):
            say(f"healthchecks ping {failed}" if failed else "healthchecks ping delivered again")
            state["ping_failed"] = failed
    if state != before:
        save_state(state)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # keep the LaunchAgent log readable
        say(f"error: {exc!r}")
        sys.exit(1)
