#!/usr/bin/env bash
# Image tools for the "image" job, on the machine that makes pictures (an NVIDIA GPU, CUDA 12 driver). Run as
# yourself (not sudo); safe to run again (finished files are kept, broken downloads resume):
#   ./setup/image-tools.sh            downloads what's missing and checks every file's sha256
#   ./setup/image-tools.sh status     shows what's there
# What it puts where (nothing else changes; about 12 GB; all Apache-2.0 licensed, none needs a login):
#   ~/Apps/sd.cpp/                stable-diffusion.cpp, the prebuilt Linux CUDA 12 build (sd-cli; its CUDA libraries
#                                 come with it: no CUDA toolkit needed), pinned to release master-1352-400a530
#   ~/Apps/sd.cpp/models/         Z-Image-Turbo Q8_0 (the picture model), its Qwen3-4B Q8_0 text encoder, the FLUX VAE
# Then restart the daemon so it sees sd-cli:  systemctl --user restart aistationd
set -euo pipefail
SD="$HOME/Apps/sd.cpp"
M="$SD/models"
REL=master-1352-400a530
ZIP=sd-master-400a530-bin-Linux-Ubuntu-24.04-x86_64-cuda12.zip
ZIP_SHA=371de58a09cde25469771796e8d7fdd49d81d902bd8c722ec7bf110aa2abb4ef
HF=https://huggingface.co
# name | url (pinned revision) | sha256
FILES=(
  "z_image_turbo-Q8_0.gguf|$HF/leejet/Z-Image-Turbo-GGUF/resolve/c61c0e422dc8b541b7548cf33a4ef8302b0f8085/z_image_turbo-Q8_0.gguf|df1c5baa86d1398c979495a6072dbcee79444fdb884a2445582ba0769c44e9a1"
  "Qwen3-4B-Instruct-2507-Q8_0.gguf|$HF/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/a06e946bb6b655725eafa393f4a9745d460374c9/Qwen3-4B-Instruct-2507-Q8_0.gguf|391c1e410fd9f4cf2de2b510273b56a84c19ce18f4fa3bfb3774031dac4ef068"
  "ae.safetensors|$HF/Comfy-Org/z_image_turbo/resolve/6fc90a3b1b653e935a0d175e260736de25b84df5/split_files/vae/ae.safetensors|afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38"
)

status() {
  printf "sd-cli:  %s\n" "$([ -x "$SD/sd-cli" ] && "$SD/sd-cli" --version 2>&1 | head -1 || echo missing)"
  for f in "${FILES[@]}"; do
    n="${f%%|*}"
    printf "%-34s %s\n" "$n" "$([ -f "$M/$n" ] && du -h "$M/$n" | cut -f1 || echo missing)"
  done
  command -v nvidia-smi >/dev/null && nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader \
    || echo "nvidia-smi: missing (no NVIDIA driver?)"
}
[ "${1:-}" = status ] && { status; exit 0; }
[ "$(id -u)" != 0 ] || { echo "run as yourself, not with sudo"; exit 1; }
command -v curl >/dev/null && command -v unzip >/dev/null && command -v sha256sum >/dev/null \
  || { echo "needs curl, unzip and sha256sum: sudo apt install curl unzip coreutils"; exit 1; }
command -v nvidia-smi >/dev/null || echo "Note: no nvidia-smi here: the CUDA build needs the NVIDIA driver."
mkdir -p "$M"
free=$(df -Pk "$SD" | awk 'NR==2 {print int($4 / 1048576)}')
[ "$free" -ge 14 ] || { echo "only ${free} GB free in $SD: needs about 14 GB"; exit 1; }

fetch() {   # name url sha256 dest-folder
  local n="$1" url="$2" sha="$3" dir="$4"
  if [ -f "$dir/$n" ]; then echo "$n: there"; return; fi
  echo "$n: downloading..."
  curl -fL --retry 3 -C - -o "$dir/$n.part" "$url"
  echo "$sha  $dir/$n.part" | sha256sum -c --quiet - || { rm -f "$dir/$n.part"; echo "$n: damaged download (sha256), removed: run again"; exit 1; }
  mv "$dir/$n.part" "$dir/$n"
  echo "$n: ok"
}

if [ ! -x "$SD/sd-cli" ]; then
  fetch "$ZIP" "https://github.com/leejet/stable-diffusion.cpp/releases/download/$REL/$ZIP" "$ZIP_SHA" "$SD"
  unzip -qo "$SD/$ZIP" -d "$SD"
  rm -f "$SD/$ZIP"
  chmod +x "$SD/sd-cli"
fi
for f in "${FILES[@]}"; do
  IFS='|' read -r n url sha <<<"$f"
  fetch "$n" "$url" "$sha" "$M"
done
echo
status
echo
echo "Done. Restart the daemon so it sees sd-cli:  systemctl --user restart aistationd"
