# hustomten

[![CI](https://github.com/h-holm/hustomten/actions/workflows/ci.yml/badge.svg)](https://github.com/h-holm/hustomten/actions/workflows/ci.yml)

An English-speaking voice assistant on an Apple Silicon Mac, built on Home Assistant, with speech-to-text, the LLM and text-to-speech all running on the Mac, so no cloud service hears what is said. It is built to share a 16 GB Mac Mini with a media server: it stays small in memory, and a watchdog keeps the LLM loaded, bounds its memory and reports when any part stops working.

## What runs where

| Part | What | Runs as | Listens on |
|---|---|---|---|
| Orchestration | Home Assistant 2026.12.0, Assist pipeline "Hustomten" | Container `hustomten-homeassistant` (OrbStack, host network) | port 8123, LAN |
| Speech-to-text | `wyoming-whisper` 3.9.1 with NVIDIA Parakeet TDT 0.6B v2 (sherpa-onnx backend) | Container `hustomten-stt` | `127.0.0.1:10300` |
| Text-to-speech | `wyoming-piper` 2.5.4, voice `en_GB-alan-medium` | Container `hustomten-tts` | `127.0.0.1:10200` |
| LLM | Ollama 0.40.16 (Homebrew, pinned) with `qwen3.5:4b` on the MLX engine | LaunchAgent `local.hustomten.ollama` | `127.0.0.1:11434` |
| Watchdog | `scripts/ollama-watchdog.py`, every minute: memory, warm-up, health check | LaunchAgent `local.hustomten.ollama-watchdog` | – |
| Microphone | Home Assistant Companion app on an Android phone | Phone | – |

Port 8123 is the only one open to the LAN (plain HTTP; the phone app needs it). Home Assistant has no external URL and no remote access.

Together the three containers are limited to 3.5 GiB (`mem_limit` in `compose.yaml`), so that they fit into OrbStack next to other containers.

## How a question is answered

1. Speech-to-text turns the audio into text (0.1–0.3 s).
2. Home Assistant first tries its local sentence patterns (a few milliseconds):
   - the built-in ones, e.g. current weather and the time (24-hour answer from `custom_sentences/en/responses.yaml`);
   - the forecast patterns in `custom_sentences/en/forecast.yaml`, answered by `intent_script.yaml`: "What will the weather be tomorrow / on Thursday / this weekend?"
3. Anything else goes to the LLM (about 2.5 s when warm). For forecast questions it calls `script.get_weather_forecast`.
4. Piper speaks the answer.

## Why these parts

- **Speech-to-text: Parakeet** through the official `wyoming-whisper` server (the one behind Home Assistant's Whisper add-on), which picks Parakeet for English. It is more accurate and much faster than Whisper for English, and fast enough on the CPU. Fallback: `faster-whisper` with a Whisper model (see `compose.yaml`).
- **LLM: `qwen3.5:4b` on Ollama, natively on macOS**, because containers on a Mac get no GPU. It has native tool calling and takes 4.3 GB; `qwen3.5:9b` (~8 GB) doesn't fit next to a media server on 16 GB. Thinking must be off (`think: false` in the agent): with it on, answers took 40–150 s.
- **Ollama's MLX engine, not the GGUF (llama.cpp) build of the model.** The GGUF build keeps its memory flat, but it re-reads ~512 prompt tokens for every question (Ollama fixes llama.cpp's batch size at 512), so answers with a tool call took 3.5 s or more, against ~2.6 s on MLX. The MLX engine's growing prompt cache is what the watchdog is for (see "Memory").
- **Piper**, British voice "Alan": fast and small, CPU only.
- **Weather from Met.no**, Home Assistant's default: free, no API key.

## Requirements

- **An Apple Silicon Mac** with 16 GB of memory or more. Ollama's MLX engine needs Apple Silicon, and the Ollama LaunchAgent expects Homebrew in `/opt/homebrew`. Built on a Mac Mini M4 with 16 GB that also runs a media server; tested on macOS 15.7.
- **Homebrew**, and its Python for the scripts: `brew install python` (3.12 or later; tested with 3.15). The scripts use the standard library only.
- **OrbStack**, set to start at login (tested with 2.2.5).
- **Versions as tested:** Ollama 0.40.16 with `qwen3.5:4b`; Home Assistant 2026.12.0, `wyoming-whisper` 3.9.1 and `wyoming-piper` 2.5.4, pinned in `compose.yaml`. `scripts/install-ollama.sh` installs Homebrew's current Ollama, which then stays pinned (see "Upgrades").
- **A microphone:** the Home Assistant Companion app on a phone on the same LAN (tested on Android).
- **Optional:** a [healthchecks.io](https://healthchecks.io) account (the free plan is enough), for an alert when the assistant stops working.

## Setting it up

1. Clone the repo where it can stay (the watchdog runs from the checkout) and create the settings file:
   ```sh
   git clone https://github.com/h-holm/hustomten.git && cd hustomten
   cp .env.example .env && chmod 600 .env
   ```
2. Ollama as a LaunchAgent, pinned (see "Upgrades"):
   ```sh
   scripts/install-ollama.sh     # installs Ollama, pulls the model
   brew pin ollama mlx mlx-c
   ```
3. The containers: `docker compose up -d`. The first start downloads the speech-to-text model and the voice.
4. Home Assistant: follow `homeassistant/README.md` (onboarding, access token, integrations, the LLM agent, exposed entities, the pipeline, the phone).
5. Put the phone's Home Assistant device ID into `WARM_UP_DEVICE` in `.env` (see "The warm-up asks as the phone").
6. The watchdog: `scripts/install-ollama-watchdog.sh`.
7. Optional, the health check: create the check on healthchecks.io and put its ping address into `HC_PING_URL` in `.env` (see "Health check").

## Testing

`scripts/make-test-audio.sh` creates the test recordings with macOS's `say`, in the git-ignored `recordings/`.

| Command | What it checks |
|---|---|
| `scripts/pipeline-test.py recordings/tts-00.wav` | Audio through the whole pipeline, with timings per stage |
| `scripts/ask.py "question"` | Text straight to the LLM agent, timed |
| `scripts/ask.py --pipeline "What time is it?"` | Text through Home Assistant's local patterns |
| `scripts/stt-test.py file.wav` | Speech-to-text alone |
| `scripts/tts-test.py --out out.wav "text"` | Piper alone |

`ask.py` and `pipeline-test.py` ask as the microphone the watchdog warms up for (`WARM_UP_DEVICE` in `.env`, see below), so their timings match real voice questions. `--device ""` asks without a device, which makes the LLM read most of its prompt again (~5 s).

The helpers `scripts/ha-api.py` (REST) and `scripts/ha-ws.py` (WebSocket) read a long-lived access token from the git-ignored `.ha-token`.

## Operations

### Memory

- The model takes 4.3 GB when freshly loaded and stays loaded (keep-alive "forever", sent by Home Assistant and the watchdog).
- Ollama's MLX prompt cache grows about 0.35 GiB per LLM question and is only freed by unloading the model. That is by design: Ollama 0.40.16 lets it grow to 8 GiB and has no setting to lower that (ollama/ollama#18131 and #19435 ask for one). The watchdog bounds it by reloading the model and warming it up again (15–25 s) when no question came in for a while:

  | Model size | No question for |
  |---|---|
  | over 6.5 GB | 1 minute |
  | over 5.5 GB | 20 minutes |
  | over 4.8 GB | 60 minutes |
  | over 4.8 GB while macOS reports memory pressure | 1 minute |

- Memory pressure turns yellow at roughly 5.7–7 GB, depending on what else runs. A burst of questions without an idle minute in between can get there before the watchdog can step in.
- Logs: `~/Library/Logs/hustomten/ollama-watchdog.log` and `ollama.log` (no rotation; the Ollama log was 4.8 MB after two weeks, and the watchdog reads only its last 512 KiB).

### Health check

At the end of every run, the watchdog checks the whole assistant:

- Ollama answers, and the model is loaded and warmed up;
- Home Assistant's API answers with the token in `.ha-token`;
- speech-to-text (port 10300) and Piper (port 10200) answer a Wyoming "describe" with their info. Their containers' own health checks use the same probe; this one also goes through OrbStack's port forwarding.

When all of that holds, it pings the healthchecks.io check whose address is `HC_PING_URL` in the git-ignored `.env` (no address, no ping). A run that finds a problem sends nothing, so the check alerts once pings have been missing for its grace period. A model reload, a container upgrade or the minutes after a login stay well inside it. So does a model loaded by hand, which counts as a problem until it unloads by itself, 3 minutes after its last request. The ping has no body, so nothing about the questions leaves the Mac.

- **Settings on healthchecks.io:** Simple, period 1 minute, grace 15 minutes, notifications by email or ntfy. Once `.env` has the address, the check shows a ping within a minute.
- **When it alerts,** the watchdog log says why: a `health: …` line each time the problems change, and `health: all checks pass again` once they are gone. A ping that can't be delivered is logged once (`healthchecks ping not delivered …`) and not retried; noticing missing pings is healthchecks.io's job.
- **When the whole Mac is down** (off, nobody logged in, no network), the pings stop as well, so the check alerts. It can't tell a dead Mac from a dead internet connection.

### After a reboot or power cut

Ollama and the watchdog are per-user LaunchAgents and OrbStack is a login item, so everything starts when you log in, not at boot, and the health check's pings stop until then. The containers come back through `restart: unless-stopped`. The watchdog loads and warms the model. A part that is still down when it checks shows up in its log as a `health: …` line, followed by `health: all checks pass again` once everything answers. When every part is already up at its first check, the log shows only the model loading and warming up.

### Upgrades

- **Ollama** is pinned in Homebrew together with `mlx` and `mlx-c` (the libraries its model runner loads), so `brew upgrade` skips all three. A line like `ollama (0.40.16) < 0.40.17 [pinned at 0.40.16]` in Homebrew's output means it was skipped, not upgraded. The watchdog parses two kinds of lines in Ollama's log, and its size limits were tuned on 0.40.15 (they held on 0.40.16), so upgrade on purpose, at a moment when nobody is using the assistant (about a minute of downtime):
  1. `brew unpin ollama mlx mlx-c`
  2. `brew upgrade ollama mlx mlx-c`
  3. `SKIP_PULL=1 scripts/install-ollama.sh` (restarts the LaunchAgent on the new binary)
  4. `brew pin ollama mlx mlx-c`
  5. `curl -s http://127.0.0.1:11434/api/version` shows the new version.
  6. `~/Library/Logs/hustomten/ollama-watchdog.log` gets a "warmed up … 4.3 GB" line within a minute or two; then ask the assistant one question. Without that line, Ollama's log format has probably changed and the watchdog needs adjusting (`tests/test_ollama_watchdog.py` has the two line formats it expects).
  7. Update the version number in this file.
- **Containers** are pinned by tag in `compose.yaml`. Read the release notes first: for Home Assistant, look for the integrations in use (Ollama, Wyoming, Met.no, mobile app, Assist); for Piper, whether `voices.json` changes the Alan voice's files; for speech-to-text, whether the default English model or the sherpa backend changes. Then (about a minute of downtime):
  1. Change the tags in `compose.yaml`, then `docker compose pull` (the old containers keep running).
  2. `docker compose stop homeassistant`, then copy `homeassistant/config/.storage`, `.HA_VERSION` and `home-assistant_v2.db*` to a new folder under `homeassistant/config/backups/` (git-ignored). Copying while Home Assistant is stopped keeps the database copy consistent.
  3. `docker compose up -d`. This recreates only this project's three containers.
  4. Check: `docker ps` shows both Wyoming containers healthy, Home Assistant's log has no new errors, and all integrations are loaded (`scripts/ha-ws.py '{"type": "config_entries/get"}'`).
  5. Test: `scripts/pipeline-test.py recordings/tts-00.wav recordings/tts-05.wav` (local answers), then one `scripts/ask.py` question. Ollama's log should show nearly the whole prompt coming from the cache (`matched=… cached=…` close to `total=…`). If not, Home Assistant now builds a different prompt and the watchdog's warm-up no longer matches it.
  6. Update the versions in this file. Delete the backup copy once the new version has run fine for a few days.

  To roll back, put the old tag back, stop Home Assistant, restore the copied files and `docker compose up -d`.

### Things that are deliberately the way they are

- **Ollama's defaults in the plist** (context 4096, keep-alive 3m) only apply to requests that don't send their own values. The 3m makes a test model loaded by hand unload by itself, after which the watchdog reloads the assistant's model.
- **Home Assistant's login-attempt limit stays off** (`login_attempts_threshold`, off by default). OrbStack forwards LAN connections so that Home Assistant sees every client as `127.0.0.1`, so a ban after a few wrong passwords from any one device would lock out all of them at once: phones, browsers and the scripts.
- **The warm-up asks as the phone.** Home Assistant builds the LLM prompt per device: a device that can run timers gets seven timer tools (~700 tokens), and a device in an area gets a "You are in area X" line. The phone qualifies for the timer tools because the Companion app gets push notifications. The prompt cache only helps a prompt identical to the one it warmed, so the watchdog's warm-up questions carry `WARM_UP_DEVICE` from `.env`. When a dedicated microphone replaces the phone, put its device ID there (it is in the address of the device's page in Home Assistant). Questions from any other device, or without one, get little from the warm-up and typically take ~5 s longer on their first LLM call.
- **The watchdog runs straight from this folder.** An edit to `scripts/ollama-watchdog.py` or `.env` is live within a minute, a half-finished one too (see "Development").
- **The access token** in `.ha-token` is also what the watchdog uses for the warm-up and the health check. If the token is deleted in Home Assistant, both fail every minute (see the watchdog log), the healthchecks.io check alerts, Home Assistant shows a "Login attempt failed" notification, and the first LLM answers after each reload are slow.
- **Analytics** in Home Assistant are switched off.

## Files

| Path | Content |
|---|---|
| `compose.yaml` | The three containers |
| `.env.example` | Template for the git-ignored `.env`: the warm-up device and the healthchecks.io ping address |
| `launchd/` | LaunchAgent templates for Ollama and the watchdog |
| `scripts/` | Install scripts, the watchdog, test helpers |
| `tests/` | Unit tests for the watchdog |
| `homeassistant/config/` | Hand-written YAML: the forecast script, the local forecast intent, response overrides |
| `homeassistant/README.md` | How to recreate the settings Home Assistant stores itself |
| `.github/workflows/ci.yml` | CI, see "Development" |

## Development

- **Python:** standard library only, Python 3.12 or later. The watchdog's LaunchAgent runs Homebrew's `/opt/homebrew/bin/python3`.
- **Shell:** bash with `set -euo pipefail`, clean under shellcheck, and it must parse with the bash 3.2 that macOS ships as `/bin/bash`.
- **Secrets:** the access token lives in `.ha-token`, the settings in `.env`, both git-ignored and `chmod 600`. Neither goes on a command line, into a log or into a commit.
- **The watchdog is live:** its LaunchAgent runs `scripts/ollama-watchdog.py` from the checkout every minute. Edit a copy, test it, then move it into place with `mv`.
- **Checks to run before a commit:**
  ```sh
  shellcheck scripts/*.sh
  python3 -I tests/test_ollama_watchdog.py
  ```
  The tests need no network and no running service, so they are safe next to the live watchdog.

CI (`.github/workflows/ci.yml`) runs on every push and needs no secrets and no running service. It checks:

- shellcheck, `docker compose config`, Home Assistant's own `check_config` on `homeassistant/config/` with the pinned image, and a parse of the custom sentences;
- on Python 3.12 and the latest release: the scripts compile, the test helpers answer `--help`, and the watchdog's unit tests pass;
- on macOS: the shell scripts parse with the bash 3.2 in `/bin/bash`, and the rendered LaunchAgents pass `plutil -lint`.

## License

[MIT](LICENSE)
