#!/usr/bin/env bash
# Generate English test commands as 16 kHz mono 16-bit WAVs with macOS `say`.
# Output: recordings/tts-NN.wav (git-ignored) plus recordings/expected.txt.
set -euo pipefail

OUT="$(cd "$(dirname "$0")/.." && pwd)/recordings"
VOICE="${VOICE:-Samantha}"
mkdir -p "$OUT"

phrases=(
  "What will the weather be tomorrow?"
  "What's the weather like?"
  "Turn on the living room lamp."
  "Turn off all the lights in the kitchen."
  "Set a timer for five minutes."
  "What time is it?"
  "Is it going to rain this weekend?"
  "Play the next episode on Jellyfin."
  "Set the bedroom temperature to twenty one degrees."
  "Add milk and eggs to the shopping list."
)

: > "$OUT/expected.txt"
for i in "${!phrases[@]}"; do
  f="$OUT/tts-$(printf '%02d' "$i").wav"
  say -v "$VOICE" -o "$f" --file-format=WAVE --data-format=LEI16@16000 "${phrases[$i]}"
  echo "$(basename "$f")	${phrases[$i]}" >> "$OUT/expected.txt"
done
echo "Wrote ${#phrases[@]} files to $OUT"
