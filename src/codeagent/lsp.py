"""Optional compiler-backed semantic resolution through Language Server Protocol.

Set CODEAGENT_LSP_<LANGUAGE> to an argv command (not a shell expression), e.g.
CODEAGENT_LSP_JAVA="jdtls" or CODEAGENT_LSP_CPP="clangd --background-index".
Tree-sitter remains the parser/indexer; LSP definitions provide compiler-aware targets.
"""
from __future__ import annotations
import json
import os
import queue
import shlex
import subprocess
import time
import threading
from pathlib import Path
from urllib.parse import unquote, urlparse

LANGUAGE_ENV = {
    "java": "JAVA", "kotlin": "KOTLIN", "cpp": "CPP", "c": "CPP",
    "rust": "RUST", "c_sharp": "CSHARP", "python": "PYTHON",
    "typescript": "TYPESCRIPT", "tsx": "TYPESCRIPT", "javascript": "TYPESCRIPT",
    "go": "GO", "swift": "SWIFT", "scala": "SCALA",
}
LANGUAGE_IDS = {
    "c_sharp": "csharp", "cpp": "cpp", "c": "c", "tsx": "typescriptreact",
    "typescript": "typescript", "javascript": "javascript", "kotlin": "kotlin",
}


class LSPClient:
    def __init__(self, command: str, workspace: Path, timeout: float = 20.0):
        self.workspace = workspace.resolve()
        self.timeout = timeout
        self.process = subprocess.Popen(
            shlex.split(command), cwd=self.workspace, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        if self.process.stdin is None or self.process.stdout is None:
            raise RuntimeError("Could not open language server stdio")
        self.responses: queue.Queue[dict] = queue.Queue()
        self.write_lock = threading.Lock()
        self.next_id = 1
        self.documents: dict[Path, tuple[int, str]] = {}
        self.reader = threading.Thread(target=self._read_loop, daemon=True)
        self.reader.start()
        root_uri = self.workspace.as_uri()
        try:
            self._request("initialize", {
                "processId": os.getpid(), "rootUri": root_uri, "workspaceFolders": [
                    {"uri": root_uri, "name": self.workspace.name}],
                "capabilities": {"textDocument": {"definition": {"linkSupport": True}}}})
            self._notify("initialized", {})
        except Exception:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
            raise

    def _send(self, message: dict) -> None:
        body = json.dumps(message, separators=(",", ":")).encode("utf-8")
        frame = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
        with self.write_lock:
            self.process.stdin.write(frame)
            self.process.stdin.flush()

    def _read_loop(self) -> None:
        try:
            while self.process.poll() is None:
                headers = {}
                while True:
                    line = self.process.stdout.readline()
                    if not line:
                        return
                    if line in (b"\r\n", b"\n"):
                        break
                    key, _, value = line.decode("ascii", "replace").partition(":")
                    headers[key.lower()] = value.strip()
                length = int(headers.get("content-length", "0"))
                if length <= 0 or length > 8_000_000:
                    return
                chunks = []
                remaining = length
                while remaining:
                    chunk = self.process.stdout.read(remaining)
                    if not chunk:
                        return
                    chunks.append(chunk)
                    remaining -= len(chunk)
                payload = b"".join(chunks)
                    return
                message = json.loads(payload.decode("utf-8"))
                if "id" in message and "method" not in message:
                    self.responses.put(message)
        except (OSError, ValueError, json.JSONDecodeError):
            return

    def _notify(self, method: str, params: dict) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _request(self, method: str, params: dict) -> dict:
        request_id = self.next_id
        self.next_id += 1
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - __import__("time").monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Language server timed out: {method}")
            message = self.responses.get(timeout=remaining)
            if message.get("id") == request_id:
                if "error" in message:
                    raise RuntimeError(f"Language server error: {message['error']}")
                return message.get("result") or {}

    @staticmethod
    def _uri_path(uri: str) -> Path:
        parsed = urlparse(uri)
        value = unquote(parsed.path)
        if os.name == "nt" and len(value) > 2 and value[0] == "/" and value[2] == ":":
            value = value[1:]
        return Path(value).resolve()

    def definition(self, path: Path, line: int, callee: str, language: str) -> list[dict]:
        path = path.resolve()
        source = path.read_text(encoding="utf-8", errors="replace")
        lines = source.splitlines()
        if line < 0 or line >= len(lines):
            return []
        name = callee.rsplit(".", 1)[-1]
        column = lines[line].rfind(name)
        if column < 0:
            return []
        previous = self.documents.get(path)
        if previous is None:
            version = 1
            self._notify("textDocument/didOpen", {
                "textDocument": {"uri": path.as_uri(), "languageId": LANGUAGE_IDS.get(language, language),
                                 "version": version, "text": source}})
        elif previous[1] != source:
            version = previous[0] + 1
            self._notify("textDocument/didChange", {
                "textDocument": {"uri": path.as_uri(), "version": version},
                "contentChanges": [{"text": source}]})
        else:
            version = previous[0]
        self.documents[path] = (version, source)
        result = self._request("textDocument/definition", {
            "textDocument": {"uri": path.as_uri()},
            "position": {"line": line, "character": column}})
        locations = result if isinstance(result, list) else [result] if isinstance(result, dict) else []
        found = []
        for location in locations:
            uri = location.get("targetUri") or location.get("uri")
            range_data = location.get("targetSelectionRange") or location.get("targetRange") or location.get("range") or {}
            if not uri:
                continue
            target = self._uri_path(uri)
            try:
                rel = target.relative_to(self.workspace).as_posix()
            except ValueError:
                continue
            start = range_data.get("start", {})
            found.append({"path": rel, "line": int(start.get("line", 0)) + 1})
        return found

    def close(self) -> None:
        if self.process.poll() is None:
            try:
                self._request("shutdown", {})
                self._notify("exit", {})
                self.process.wait(timeout=2)
            except Exception:
                self.process.terminate()
                try:
                    self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.process.kill()


class LSPResolver:
    def __init__(self, workspace: Path):
        self.workspace = workspace.resolve()
        self.clients: dict[str, LSPClient] = {}
        self.disabled: set[str] = set()

    def resolve(self, language: str, path: Path, line: int, callee: str) -> list[dict]:
        suffix = LANGUAGE_ENV.get(language)
        if not suffix or language in self.disabled:
            return []
        command = os.getenv(f"CODEAGENT_LSP_{suffix}", "").strip()
        if not command:
            self.disabled.add(language)
            return []
        try:
            client = self.clients.get(language)
            if client is None:
                client = LSPClient(command, self.workspace)
                self.clients[language] = client
            return client.definition(path, line - 1, callee, language)
        except Exception:
            self.disabled.add(language)
            client = self.clients.pop(language, None)
            if client is not None:
                client.close()
            return []

    def close(self) -> None:
        for client in self.clients.values():
            client.close()
        self.clients.clear()
