#!/usr/bin/env bash
# Voice tools for the "take" job, on the machine that cleans and checks voice takes. Run as yourself (not sudo):
#   ./setup/voice-tools.sh            installs what's missing; safe to run again
#   ./setup/voice-tools.sh status     shows what's there
# What it installs (and where; nothing else changes):
#   ffmpeg                  apt (asks for your password)                        required
#   deep-filter             ~/Apps/deep-filter/deep-filter (DeepFilterNet's Rust program: CPU only, no PyTorch)
#   whisper.cpp + a model   ~/Apps/whisper.cpp (built here; apt build-essential cmake git) + models/ggml-small.en.bin
# All three run on the CPU, in AIStation's light slot: they never take the GPU from Ollama.
# Then restart the daemon so it sees them:  systemctl --user restart aistationd
set -euo pipefail
APPS="$HOME/Apps"
DF="$APPS/deep-filter/deep-filter"
WH="$APPS/whisper.cpp"
MODEL="${WHISPER_MODEL:-small.en}"

status() {
  printf "ffmpeg:       %s\n" "$(command -v ffmpeg || echo missing)"
  printf "deep-filter:  %s\n" "$([ -x "$DF" ] && echo "$DF" || command -v deep-filter || echo missing)"
  printf "whisper-cli:  %s\n" "$([ -x "$WH/build/bin/whisper-cli" ] && echo "$WH/build/bin/whisper-cli" || echo missing)"
  printf "models:       %s\n" "$(ls "$WH"/models/ggml-*.bin 2>/dev/null | xargs -r -n1 basename | tr '\n' ' ' || true)"
}
[ "${1:-}" = status ] && { status; exit 0; }
[ "$(id -u)" != 0 ] || { echo "run as yourself, not with sudo (it asks for sudo only for apt)"; exit 1; }

need=()
command -v ffmpeg >/dev/null || need+=(ffmpeg)
[ -x "$WH/build/bin/whisper-cli" ] || { command -v cmake >/dev/null || need+=(cmake); command -v git >/dev/null || need+=(git)
                                         command -v g++ >/dev/null || need+=(build-essential); }
command -v curl >/dev/null || need+=(curl)
if [ ${#need[@]} -gt 0 ]; then
  echo "Installing with apt (needs your password): ${need[*]}"
  sudo apt install -y "${need[@]}"
fi

if [ ! -x "$DF" ]; then
  echo "Getting deep-filter (DeepFilterNet, Rust build) from its GitHub releases ..."
  url="$(curl -fsSL https://api.github.com/repos/Rikorose/DeepFilterNet/releases/latest | python3 -c '
import json, sys
assets = json.load(sys.stdin).get("assets", [])
pick = [a["browser_download_url"] for a in assets
        if "x86_64" in a["name"] and "linux" in a["name"] and not a["name"].endswith((".sha256", ".tar.gz", ".zip"))]
print(pick[0] if pick else "")')"
  if [ -z "$url" ]; then
    echo "  couldn't find a Linux x86-64 deep-filter in the latest release; the take job uses ffmpeg's cleanup instead"
  else
    mkdir -p "$(dirname "$DF")"
    curl -fL --progress-bar -o "$DF.part" "$url" && chmod +x "$DF.part" && mv "$DF.part" "$DF"
    "$DF" --version || { echo "  deep-filter doesn't run here; removed"; rm -f "$DF"; }
  fi
fi

if [ ! -x "$WH/build/bin/whisper-cli" ]; then
  echo "Building whisper.cpp in $WH (CPU; a few minutes) ..."
  mkdir -p "$APPS"
  [ -d "$WH/.git" ] || git clone --depth 1 https://github.com/ggml-org/whisper.cpp "$WH"
  cmake -S "$WH" -B "$WH/build" -DCMAKE_BUILD_TYPE=Release >/dev/null
  cmake --build "$WH/build" -j"$(nproc)" --config Release --target whisper-cli
fi
if [ ! -f "$WH/models/ggml-$MODEL.bin" ]; then
  echo "Downloading the whisper model $MODEL ..."
  (cd "$WH" && sh ./models/download-ggml-model.sh "$MODEL")
fi

echo
status
echo
echo "Done. Restart AIStation's daemon so the take job uses them:  systemctl --user restart aistationd"
