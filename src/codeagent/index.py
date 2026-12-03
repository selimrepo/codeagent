"""Incremental lexical and Python-AST repository index backed by SQLite FTS5."""
import ast
import hashlib
import sqlite3
from pathlib import Path

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build", ".next", ".codeagent"}
CODE_SUFFIXES = {".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".kt", ".rs", ".go", ".cs", ".cpp", ".h", ".hpp", ".sql", ".yaml", ".yml", ".toml", ".md"}

class CodeIndex:
    def __init__(self, workspace: Path, db_path: Path | None = None):
        self.workspace = workspace.resolve()
        state = self.workspace / ".codeagent"
        state.mkdir(exist_ok=True)
        self.db_path = db_path or state / "index.sqlite3"
        self.db = sqlite3.connect(self.db_path)
        self.db.execute("CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, digest TEXT NOT NULL, language TEXT, symbols TEXT)")
        self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS content USING fts5(path UNINDEXED, body)")
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def _symbols(self, path: Path, source: str) -> str:
        if path.suffix == ".py":
            try:
                tree = ast.parse(source)
                names = []
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        names.append(f"{type(node).__name__}:{node.name}:{node.lineno}")
                return "\n".join(names)
            except SyntaxError:
                return "PYTHON_PARSE_ERROR"
        return ""

    def index(self) -> dict[str, int]:
        seen: set[str] = set()
        added = changed = skipped = 0
        for file in self.workspace.rglob("*"):
            if file.is_symlink() or not file.is_file() or file.suffix.lower() not in CODE_SUFFIXES:
                continue
            relative = file.relative_to(self.workspace)
            if any(part in SKIP_DIRS for part in relative.parts):
                continue
            rel = relative.as_posix()
            seen.add(rel)
            try:
                raw = file.read_bytes()
                if len(raw) > 1_000_000 or b"\x00" in raw:
                    skipped += 1
                    continue
                source = raw.decode("utf-8", errors="replace")
            except OSError:
                skipped += 1
                continue
            digest = hashlib.sha256(raw).hexdigest()
            previous = self.db.execute("SELECT digest FROM files WHERE path=?", (rel,)).fetchone()
            if previous and previous[0] == digest:
                continue
            if previous:
                changed += 1
            else:
                added += 1
            symbols = self._symbols(file, source)
            self.db.execute("INSERT OR REPLACE INTO files(path,digest,language,symbols) VALUES(?,?,?,?)", (rel, digest, file.suffix.lower(), symbols))
            self.db.execute("DELETE FROM content WHERE path=?", (rel,))
            self.db.execute("INSERT INTO content(path,body) VALUES(?,?)", (rel, source))
        self.db.commit()
        return {"added": added, "changed": changed, "skipped": skipped}

    def search(self, query: str, limit: int = 20) -> list[dict[str, str]]:
        rows = self.db.execute(
            "SELECT files.path, files.language, files.symbols, snippet(content,1,'[',']',' … ',12) "
            "FROM content JOIN files ON files.path=content.path WHERE content MATCH ? LIMIT ?",
            (query, max(1, min(limit, 100))),
        ).fetchall()
        return [{"path": r[0], "language": r[1] or "", "symbols": r[2] or "", "snippet": r[3]} for r in rows]

    def symbols(self, limit: int = 200) -> list[dict[str, str]]:
        rows = self.db.execute("SELECT path,symbols FROM files WHERE symbols != '' LIMIT ?", (limit,)).fetchall()
        return [{"path": path, "symbols": symbols} for path, symbols in rows]
