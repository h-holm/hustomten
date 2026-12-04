#!/usr/bin/env python3
"""Unit tests for scripts/ollama-watchdog.py: its reload rules, and the parts that
read Ollama's log and .env. They need no network and no running service, so they
are safe to run next to the live watchdog.

Usage: python3 -I tests/test_ollama_watchdog.py [-v]
"""
import importlib.util
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("ollama_watchdog", REPO / "scripts" / "ollama-watchdog.py")
wd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wd)

GB = 1e9
MINUTE = 60


def request_line(when, path="/api/chat", method="POST"):
    """A request line as Ollama 0.40.16 logs it."""
    return f'[GIN] {when:%Y/%m/%d - %H:%M:%S} | 200 |    2.512s |       127.0.0.1 | {method:<8} "{path}"'


def runner_line(stamp, model):
    """A runner start as Ollama 0.40.16 logs it."""
    return (f'time={stamp} level=INFO source=client.go:508 '
            f'msg="starting mlx runner subprocess" model={model} port=53116')


class ReloadRules(unittest.TestCase):
    """The table in README.md, "Memory"."""

    def check(self, size, idle, pressure, expected):
        self.assertEqual(wd.should_reload(size, idle, pressure), expected,
                         f"{size / GB} GB, idle {idle} s, memory pressure {pressure}")

    def test_a_freshly_loaded_model_stays(self):
        self.check(4.4 * GB, 24 * 60 * MINUTE, 4, False)

    def test_over_6_5_gb_after_1_minute(self):
        self.check(6.6 * GB, 1 * MINUTE - 1, 1, False)
        self.check(6.6 * GB, 1 * MINUTE, 1, True)

    def test_over_5_5_gb_after_20_minutes(self):
        self.check(5.6 * GB, 20 * MINUTE - 1, 1, False)
        self.check(5.6 * GB, 20 * MINUTE, 1, True)

    def test_over_4_8_gb_after_60_minutes(self):
        self.check(4.9 * GB, 60 * MINUTE - 1, 1, False)
        self.check(4.9 * GB, 60 * MINUTE, 1, True)

    def test_over_4_8_gb_under_memory_pressure_after_1_minute(self):
        for pressure in (2, 4):
            self.check(4.9 * GB, 1 * MINUTE - 1, pressure, False)
            self.check(4.9 * GB, 1 * MINUTE, pressure, True)


class OllamaLog(unittest.TestCase):
    def test_idle_time_counts_from_the_last_chat_request(self):
        now = datetime.now()
        tail = "\n".join([
            request_line(now - timedelta(minutes=30)),
            request_line(now - timedelta(minutes=5)),
            request_line(now - timedelta(minutes=1), "/api/generate"),  # the watchdog's own load
            request_line(now, "/api/ps", "GET"),
        ])
        self.assertAlmostEqual(wd.seconds_since_last_chat(tail), 5 * MINUTE, delta=5)

    def test_no_chat_request_in_the_log(self):
        self.assertIsNone(wd.seconds_since_last_chat(""))
        self.assertIsNone(wd.seconds_since_last_chat(request_line(datetime.now(), "/api/ps", "GET")))

    def test_the_newest_runner_start_of_the_model(self):
        other = runner_line("2026-01-05T10:00:00.000+01:00", "another-model:1b")
        tail = "\n".join([
            runner_line("2026-01-05T08:00:00.000+01:00", wd.MODEL),
            runner_line("2026-01-05T09:00:00.000+01:00", wd.MODEL),
            other,
        ])
        self.assertEqual(wd.last_runner_start(tail), "2026-01-05T09:00:00.000+01:00")
        self.assertIsNone(wd.last_runner_start(other))


class WarmUp(unittest.TestCase):
    def test_home_assistant_not_up_yet(self):
        """After a login Ollama is often up minutes before Home Assistant. A refused
        warm-up must fail like any other, so that the run still reports its health."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        folder = Path(folder.name)
        # warm_up_if_needed loads ha-api.py from the watchdog's own folder
        (folder / "ha-api.py").write_text(
            "import urllib.error\n"
            "def call(*args):\n"
            "    raise urllib.error.URLError(ConnectionRefusedError(61, 'Connection refused'))\n"
        )
        said = []
        for name, value in [("__file__", str(folder / "ollama-watchdog.py")), ("ENV_FILE", folder / ".env"),
                            ("STATE", folder / "state.json"), ("say", said.append)]:
            self.addCleanup(setattr, wd, name, getattr(wd, name))
            setattr(wd, name, value)
        state = {}
        self.assertFalse(wd.warm_up_if_needed(runner_line("2026-01-05T08:00:00.000+01:00", wd.MODEL), state))
        self.assertEqual(state, {})
        self.assertEqual(len(said), 1)
        self.assertIn("Connection refused", said[0])


class EnvFile(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, wd, "ENV_FILE", wd.ENV_FILE)
        wd.ENV_FILE = Path(folder.name) / ".env"

    def test_settings(self):
        wd.ENV_FILE.write_text(
            "# WARM_UP_DEVICE=commented-out\n"
            "WARM_UP_DEVICE=0123456789abcdef0123456789abcdef\n"
            "HC_PING_URL='https://hc-ping.com/example'\n"
            "EMPTY=\n"
        )
        self.assertEqual(wd.env_setting("WARM_UP_DEVICE"), "0123456789abcdef0123456789abcdef")
        self.assertEqual(wd.env_setting("HC_PING_URL"), "https://hc-ping.com/example")
        self.assertEqual(wd.env_setting("EMPTY"), "")
        self.assertEqual(wd.env_setting("MISSING"), "")

    def test_no_env_file(self):
        self.assertEqual(wd.env_setting("WARM_UP_DEVICE"), "")

    def test_the_example_has_every_setting_empty(self):
        wd.ENV_FILE = REPO / ".env.example"
        text = "\n" + wd.ENV_FILE.read_text()
        for name in ("WARM_UP_DEVICE", "HC_PING_URL"):
            self.assertIn(f"\n{name}=", text)
            self.assertEqual(wd.env_setting(name), "")


class PingAddress(unittest.TestCase):
    def test_ping_addresses(self):
        for url in ("https://hc-ping.com/0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0",
                    "https://hc-ping.com/ping-key_1/check-slug"):
            self.assertIsNotNone(wd.HC_PING_URL.fullmatch(url), url)

    def test_anything_else_is_not_sent(self):
        for url in ("http://hc-ping.com/check", "https://hc-ping.com/", "https://hc-ping.com/check?x=1",
                    "https://hc-ping.com/check now", "file:///etc/hosts"):
            self.assertTrue(wd.ping(url).startswith("not sent"), url)


if __name__ == "__main__":
    unittest.main()
