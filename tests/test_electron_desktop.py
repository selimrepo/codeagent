from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_electron_workspace_has_command_palette_and_panel_shortcuts():
    html = (ROOT / "src" / "codeagent" / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="command-palette"' in html
    assert 'id="palette-search"' in html
    assert "Ctrl+Shift+E" in html
    assert "Ctrl+Shift+B" in html
    assert "function openPalette()" in html
    assert "\\n$('save').onclick" not in html


def test_electron_uses_chromium_without_external_webview_runtime():
    package = (ROOT / "package.json").read_text(encoding="utf-8")
    main = (ROOT / "electron" / "main.cjs").read_text(encoding="utf-8")
    assert '"electron"' in package
    assert '"dist:win": "electron-builder --win nsis --publish never"' in package
    assert '"dist:linux": "electron-builder --linux dir --publish never"' in package
    assert "contextIsolation: true" in main
    assert "nodeIntegration: false" in main
    assert "webSecurity: true" in main
    assert "webview2" not in main.casefold()
    assert "webkitgtk" not in main.casefold()


def test_packaged_backend_uses_writable_default_workspace_and_persists_logs():
    main = (ROOT / "electron" / "main.cjs").read_text(encoding="utf-8")
    assert 'path.join(app.getPath("documents"), "CodeAgentWorkspace")' in main
    assert 'path.join(app.getPath("userData"), "logs")' in main
    assert "exit code:" in main
    assert "backend.log" in main


def test_linux_distribution_is_portable_tarball_without_appimage_fuse():
    script = (ROOT / "scripts" / "build_linux.sh").read_text(encoding="utf-8")
    assert 'electron-builder --linux dir' in (ROOT / "package.json").read_text(encoding="utf-8")
    assert "CodeAgent-Linux-x86_64.tar.gz" in script
    assert "AppImage" not in script
