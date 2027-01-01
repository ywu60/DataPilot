#!/bin/bash
# Sets up and runs a language model on this Mac, inside the project folder only.
#
#   bash scripts/local_model.sh setup   download the runtime and one model (about 2.7 GB)
#   bash scripts/local_model.sh serve   run it until Ctrl+C; accepts only this computer
#   bash scripts/local_model.sh status  show the runtime version and the installed model
#
# Everything goes to .cache/local-model/, which Git ignores. Delete that folder to remove it.
# It needs no administrator rights and changes no other settings. After setup, no internet
# connection is needed, and the runtime's cloud features are switched off.
set -euo pipefail

VERSION=v0.40.22
ARCHIVE_SHA256=52d17a0e4611b998c30aab437361a93503e0a9d0c9dc89e8f7eec21794aaa042
MODEL=qwen3:4b
MODEL_DIGEST=359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7
ADDRESS=127.0.0.1:11434

PLACE="$(cd "$(dirname "$0")/.." && pwd)/.cache/local-model"
ARCHIVE="$PLACE/download/ollama-darwin.tgz"

hash_of() { shasum -a 256 "$1" | cut -d' ' -f1; }

# A clean environment: no keys, no proxies, and the program's own home folder.
start() {
  exec env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin HOME="$PLACE/home" TMPDIR="${TMPDIR:-/tmp}" \
    OLLAMA_HOST="$ADDRESS" OLLAMA_MODELS="$PLACE/models" OLLAMA_NO_CLOUD=1 \
    OLLAMA_CONTEXT_LENGTH=8192 OLLAMA_NUM_PARALLEL=1 OLLAMA_MAX_LOADED_MODELS=1 \
    OLLAMA_MAX_QUEUE=1 OLLAMA_KEEP_ALIVE=10m "$PLACE/ollama/ollama" "$@"
}
runtime() { (start "$@"); }

answers() { curl -fs --noproxy '*' --max-time 2 "http://$ADDRESS/api/version" >/dev/null; }

setup() {
  [ "$(uname -s)" = Darwin ] || { echo "This script supports macOS only." >&2; exit 1; }
  mkdir -p "$PLACE"/{download,ollama,home,models}
  if [ ! -f "$ARCHIVE" ] || [ "$(hash_of "$ARCHIVE")" != "$ARCHIVE_SHA256" ]; then
    echo "Downloading Ollama $VERSION (about 190 MB)"
    curl -fL --proto '=https' --max-time 1800 -o "$ARCHIVE" \
      "https://github.com/ollama/ollama/releases/download/$VERSION/ollama-darwin.tgz"
  fi
  if [ "$(hash_of "$ARCHIVE")" != "$ARCHIVE_SHA256" ]; then
    echo "The download does not have the expected checksum, so it was not unpacked." >&2
    exit 1
  fi
  tar xzf "$ARCHIVE" -C "$PLACE/ollama"
  codesign --verify --strict "$PLACE/ollama/ollama"
  if answers; then
    echo "Something already answers at $ADDRESS. Stop it first, then run setup again." >&2
    exit 1
  fi
  (start serve) 2>"$PLACE/setup.log" &
  local server=$!
  trap "kill $server 2>/dev/null || true" EXIT
  for _ in $(seq 50); do answers && break; sleep 0.2; done
  echo "Downloading $MODEL (about 2.5 GB)"
  runtime pull "$MODEL"
  if ! curl -fs --noproxy '*' "http://$ADDRESS/api/tags" | grep -q "\"digest\":\"$MODEL_DIGEST\""; then
    echo "$MODEL is not the version that was tested with DataPilot." >&2
    exit 1
  fi
  echo "Ready. Next: bash scripts/local_model.sh serve"
}

case "${1:-}" in
  setup) setup ;;
  serve)
    [ -x "$PLACE/ollama/ollama" ] || { echo "Run setup first." >&2; exit 1; }
    if answers; then echo "Something already answers at $ADDRESS." >&2; exit 1; fi
    start serve ;;
  status)
    runtime --version
    runtime list ;;
  *) echo "usage: bash scripts/local_model.sh setup|serve|status" >&2; exit 2 ;;
esac
