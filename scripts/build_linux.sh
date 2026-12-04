#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

python -m pip install --upgrade pip
python scripts/vendor_monaco.py
python -m pip install -e ".[desktop]" pyinstaller

rm -rf build dist
python -m PyInstaller --noconfirm --clean --onefile --console \
  --name codeagent --paths src \
  --collect-all tree_sitter_language_pack scripts/cli_entry.py
python -m PyInstaller --noconfirm --clean --onefile --windowed \
  --name CodeAgentDesktop --paths src \
  --collect-all tree_sitter_language_pack --collect-data codeagent --collect-all webview --collect-all uvicorn --collect-all fastapi --hidden-import codeagent.web_workspace scripts/desktop_entry.py

test -x dist/codeagent
test -x dist/CodeAgentDesktop

mkdir -p release
tar -czf release/CodeAgent-linux-x86_64.tar.gz \
  -C dist codeagent CodeAgentDesktop
sha256sum release/CodeAgent-linux-x86_64.tar.gz > release/SHA256SUMS-linux.txt
