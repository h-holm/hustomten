# Home Assistant configuration

Hand-written YAML lives in `config/` (versioned). Everything below is stored by
Home Assistant in `config/.storage/` (git-ignored, contains personal data), so
these are the steps to recreate it when Home Assistant is set up from scratch or
`.storage` is lost.

1. **Onboarding** at `http://<this Mac>:8123`: language English, the home's
   location (the Met.no forecast, `weather.home`, uses it) and the admin user.
   Afterwards, remove the Google Translate text-to-speech integration that
   onboarding adds (a cloud service).
2. **Access token:** create a long-lived access token (Profile → Security), copy
   it, and save it from the clipboard, in the repo's root, so that it never
   shows up in the shell's history and the file is private from the start:
   ```sh
   (umask 077 && pbpaste > .ha-token) && pbcopy < /dev/null   # then empty the clipboard
   ```
   The helpers and the watchdog read it from there (`.ha-token` is git-ignored).
3. **The integrations, the agent and the pipeline:** the commands below, run
   from the repo's root.
4. **The phone:** install the Home Assistant Companion app, log in over the LAN
   and use Assist from the app; it uses the preferred pipeline. The phone's
   device ID (in the address of its device page) goes into `WARM_UP_DEVICE` in
   the repo's `.env`.

```sh
H()  { python3 -I scripts/ha-api.py "$@"; }   # REST
WS() { python3 -I scripts/ha-ws.py "$@"; }    # WebSocket

# 1. Wyoming speech-to-text (Parakeet) and text-to-speech (Piper)
for port in 10300 10200; do
  F=$(H POST /api/config/config_entries/flow '{"handler":"wyoming"}' | python3 -c 'import json,sys;print(json.load(sys.stdin)["flow_id"])')
  H POST /api/config/config_entries/flow/$F "{\"host\":\"localhost\",\"port\":$port}"
done

# 2. Ollama, plus its conversation agent (subentry)
F=$(H POST /api/config/config_entries/flow '{"handler":"ollama"}' | python3 -c 'import json,sys;print(json.load(sys.stdin)["flow_id"])')
H POST /api/config/config_entries/flow/$F '{"url":"http://localhost:11434"}'   # note the entry_id; Ollama listens on 127.0.0.1 only, HA falls back from ::1
F=$(H POST /api/config/config_entries/subentries/flow '{"handler":["<entry_id>","conversation"]}' | python3 -c 'import json,sys;print(json.load(sys.stdin)["flow_id"])')
H POST /api/config/config_entries/subentries/flow/$F '{
  "name": "Ollama qwen3.5", "model": "qwen3.5:4b",
  "prompt": "You are a voice assistant for Home Assistant.\nAnswer questions about the world truthfully.\nRespond simply and to the point in plain text.\nYour answers are read aloud, so keep them to one or two short sentences and do not use lists, markdown or emoji.\nUse the 24-hour clock and metric units.\n",
  "llm_hass_api": ["assist"], "num_ctx": 4096, "max_history": 20,
  "keep_alive": -1, "think": false}'
#    keep_alive -1 keeps the model loaded (snappy answers); the watchdog bounds the prompt-cache growth
#    this causes (README.md, "Memory"). think false: with thinking on, answers took 40–150 s.
#    num_ctx 4096 is enough: prompts with the forecast are ~2,200 tokens.

# 3. Expose only what Assist needs (every exposed entity costs LLM context).
#    The shopping list comes from the "Shopping list" integration (add it under
#    Settings → Devices & services); it is kept exposed on purpose.
WS '{"type":"homeassistant/expose_entity","assistants":["conversation"],"entity_ids":["weather.home","script.get_weather_forecast","todo.shopping_list"],"should_expose":true}'

# 4. Voice pipeline, made preferred
WS '{"type":"assist_pipeline/pipeline/create","name":"Hustomten","language":"en",
     "conversation_engine":"conversation.ollama_qwen3_5","conversation_language":"en",
     "prefer_local_intents":true,"stt_engine":"stt.faster_whisper","stt_language":"en",
     "tts_engine":"tts.piper","tts_language":"en_GB","tts_voice":"en_GB-alan-medium",
     "wake_word_entity":null,"wake_word_id":null}'                  # note the id
WS '{"type":"assist_pipeline/pipeline/set_preferred","pipeline_id":"<id>"}'

# 5. Analytics off (nothing is sent to the Home Assistant project)
WS '{"type":"analytics/preferences","preferences":{"base":false,"usage":false,"statistics":false,"diagnostics":false,"snapshots":false}}'
```

Leave the login-attempt limit (`login_attempts_threshold`) off, as it is by
default. Home Assistant sees every client as `127.0.0.1` behind OrbStack's port
forwarding, so a ban would lock out all devices at once.

## Versioned YAML in `config/`

- `scripts.yaml`: `script.get_weather_forecast`, the LLM's tool for forecast questions.
- `custom_sentences/en/forecast.yaml` and `intent_script.yaml`: forecast questions
  answered locally, without the LLM. The intent is limited to sentence matching
  (`platforms: [conversation]`); without that, Home Assistant would also offer it
  to the LLM as a second forecast tool.
- `custom_sentences/en/responses.yaml`: the time in 24-hour format.

After editing these, restart Home Assistant (`docker compose restart homeassistant`).

Testing: `scripts/pipeline-test.py recordings/tts-01.wav` (audio → STT → intent → TTS;
`tts-00.wav` is the forecast question) and `scripts/ask.py "question"` (text → Ollama agent).
