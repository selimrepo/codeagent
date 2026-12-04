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
test -f release/electron/CodeAgent-x86_64.AppImage
mkdir -p release
sha256sum release/electron/CodeAgent-x86_64.AppImage > release/SHA256SUMS-linux.txt
