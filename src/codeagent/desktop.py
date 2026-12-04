"""Native desktop shell for the Monaco-first CodeAgent workspace.

The desktop application embeds the same local web workspace used by
`codeagent-web`. It does not import or depend on Tkinter.
"""
from __future__ import annotations

import argparse
import logging
import socket
import threading
import time
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch the CodeAgent native desktop workspace")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    args = parser.parse_args()
    workspace = args.workspace.expanduser().resolve()
    if not workspace.is_dir():
        parser.error(f"Workspace does not exist: {workspace}")

    try:
        import webview
        import uvicorn
    except ImportError as exc:
        raise SystemExit(
            "The Monaco desktop requires the desktop extra. Install with: "
            "python -m pip install -e \".[desktop]\""
        ) from exc

    from .web_workspace import create_app

    monaco_loader = Path(__file__).parent / "web" / "vendor" / "monaco" / "vs" / "loader.js"
    if not monaco_loader.is_file():
        raise SystemExit("Local Monaco assets are missing. Run `python scripts/vendor_monaco.py` once before launching the desktop.")
    app = create_app(workspace)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    listener.setblocking(False)
    host, port = listener.getsockname()

    config = uvicorn.Config(app, host=host, port=port, log_level="warning",
                            access_log=False, lifespan="off")
    server = uvicorn.Server(config)
    server_thread = threading.Thread(
        target=server.run, kwargs={"sockets": [listener]},
        name="codeagent-local-server", daemon=True,
    )
    server_thread.start()

    deadline = time.monotonic() + 15
    while not server.started and server_thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.05)
    if not server.started:
        server.should_exit = True
        server_thread.join(timeout=5)
        listener.close()
        raise RuntimeError("CodeAgent local workspace server did not start")

    def request_shutdown() -> None:
        server.should_exit = True

    try:
        window = webview.create_window(
            "CodeAgent",
            f"http://{host}:{port}/",
            width=1600,
            height=1000,
            min_size=(1100, 700),
            text_select=True,
        )
        window.events.closed += request_shutdown
        webview.start(debug=False)
    finally:
        server.should_exit = True
        server_thread.join(timeout=10)
        if server_thread.is_alive():
            logging.error("CodeAgent server thread did not stop cleanly")
        listener.close()


if __name__ == "__main__":
    main()
