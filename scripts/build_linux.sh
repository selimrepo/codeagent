#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

python -m pip install --upgrade pip
python scripts/vendor_monaco.py
python -m pip install -e ".[dev]" pyinstaller

rm -rf build dist release/electron
mkdir -p dist/backend
python -m PyInstaller --noconfirm --clean --onedir --console \
  --name codeagent-web --distpath dist/backend --workpath build/backend --paths src \
  --collect-all tree_sitter_language_pack --collect-data codeagent scripts/web_entry.py

npm install --no-audit --no-fund
npm run dist:linux
APP_DIR="release/electron/linux-unpacked"
APP_EXECUTABLE="$APP_DIR/codeagent"
if [[ ! -x "$APP_EXECUTABLE" ]]; then
  echo "Expected Linux executable was not created: $APP_EXECUTABLE" >&2
  echo "Packaged files:" >&2
  find "$APP_DIR" -maxdepth 2 -type f -printf "%M %p\n" | sort >&2
  exit 1
fi
mkdir -p release
 tar -czf release/CodeAgent-Linux-x86_64.tar.gz -C release/electron linux-unpacked
mkdir -p release
sha256sum release/CodeAgent-Linux-x86_64.tar.gz > release/SHA256SUMS-linux.txt
