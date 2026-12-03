"""Tree-sitter multi-language symbol and approximate call graph index."""
from __future__ import annotations
import hashlib
import sqlite3
from pathlib import Path
from typing import Any

LANGUAGES = {
    ".py": "python", ".c": "c", ".java": "java", ".kt": "kotlin", ".kts": "kotlin",
    ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp", ".h": "cpp", ".hpp": "cpp", ".mm": "cpp",
    ".rs": "rust", ".cs": "c_sharp", ".ts": "typescript", ".tsx": "tsx",
    ".js": "javascript", ".jsx": "javascript", ".go": "go", ".rb": "ruby",
    ".php": "php", ".swift": "swift", ".scala": "scala", ".dart": "dart",
    ".sh": "bash", ".m": "objc", ".sql": "sql",
}
SKIP = {".git", ".venv", "venv", "node_modules", "target", "build", "dist", ".codeagent"}
FUNCTION_TYPES = {
    "function_definition", "function_declaration", "method_definition", "method_declaration",
    "function_item", "function_signature_item", "function", "arrow_function", "constructor_declaration",
    "class_declaration", "class_definition", "class_specifier", "struct_specifier", "enum_specifier",
    "struct_item", "interface_declaration", "enum_declaration",
}
CALL_TYPES = {"call_expression", "call", "method_invocation"}
NAME_TYPES = {"identifier", "type_identifier", "field_identifier", "property_identifier", "name"}


class TreeSitterIndex:
    """Incremental parser-backed index. Calls are syntactic edges, not data-flow proof."""

    def __init__(self, workspace: Path, db_path: Path | None = None):
        self.workspace = workspace.resolve()
        state = self.workspace / ".codeagent"
        state.mkdir(exist_ok=True)
        self.db = sqlite3.connect(db_path or state / "tree-index.sqlite3")
        self.db.execute("""CREATE TABLE IF NOT EXISTS indexed_files(
            path TEXT PRIMARY KEY, digest TEXT NOT NULL, language TEXT NOT NULL)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS nodes(
            path TEXT, digest TEXT, language TEXT, name TEXT, kind TEXT, start_line INTEGER,
            end_line INTEGER, parent TEXT, PRIMARY KEY(path,name,kind,start_line))""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS edges(
            path TEXT, caller TEXT, callee TEXT, line INTEGER, PRIMARY KEY(path,caller,callee,line))""")
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    @staticmethod
    def _text(node: Any, source: bytes) -> str:
        return source[node.start_byte:node.end_byte].decode("utf-8", "replace")

    @staticmethod
    def _last_identifier(node: Any) -> Any:
        pending = [node]
        matches = []
        while pending:
            current = pending.pop()
            if current.type in NAME_TYPES:
                matches.append(current)
            pending.extend(reversed(current.children))
        return matches[-1] if matches else None

    def _parse(self, source: bytes, lang: str) -> tuple[list[tuple], list[tuple]]:
        try:
            from tree_sitter_language_pack import get_parser
            tree = get_parser(lang).parse(source)
        except (ImportError, LookupError, ValueError):
            return [], []
        nodes = []
        edges = []
        stack = [(tree.root_node, "<module>")]
        while stack:
            node, owner = stack.pop()
            current = owner
            if node.type in FUNCTION_TYPES:
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    declarator = node.child_by_field_name("declarator")
                    name_node = self._last_identifier(declarator if declarator is not None else node)
                if name_node is not None:
                    name = self._text(name_node, source).strip()
                    if name:
                        current = name
                        nodes.append((name, node.type, node.start_point.row + 1, node.end_point.row + 1, owner))
            if node.type in CALL_TYPES:
                fn = node.child_by_field_name("function")
                if fn is None:
                    fn = node.child_by_field_name("name")
                if fn is None and node.children:
                    fn = node.children[0]
                if fn is not None:
                    callee = self._text(fn, source).strip()
                    if callee and len(callee) < 256:
                        edges.append((owner, callee, node.start_point.row + 1))
            for child in reversed(node.children):
                stack.append((child, current))
        return nodes, edges

    def index(self) -> dict[str, int]:
        added = changed = parsed = skipped = 0
        seen: set[str] = set()
        for path in self.workspace.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(self.workspace)
            if any(part in SKIP for part in relative.parts):
                continue
            lang = LANGUAGES.get(path.suffix.lower())
            if not lang:
                continue
            rel = relative.as_posix()
            try:
                raw = path.read_bytes()
                if len(raw) > 2_000_000 or b"\0" in raw:
                    skipped += 1
                    continue
            except OSError:
                skipped += 1
                continue
            seen.add(rel)
            digest = hashlib.sha256(raw).hexdigest()
            old = self.db.execute("SELECT digest FROM indexed_files WHERE path=?", (rel,)).fetchone()
            if old and old[0] == digest:
                continue
            nodes, edges = self._parse(raw, lang)
            self.db.execute("DELETE FROM nodes WHERE path=?", (rel,))
            self.db.execute("DELETE FROM edges WHERE path=?", (rel,))
            self.db.execute("INSERT OR REPLACE INTO indexed_files VALUES(?,?,?)", (rel, digest, lang))
            self.db.executemany("INSERT INTO nodes VALUES(?,?,?,?,?,?,?,?)",
                [(rel, digest, lang, *item) for item in nodes])
            self.db.executemany("INSERT INTO edges VALUES(?,?,?,?)", [(rel, *edge) for edge in edges])
            if old:
                changed += 1
            else:
                added += 1
            parsed += 1
        existing = {row[0] for row in self.db.execute("SELECT path FROM indexed_files")}
        deleted = existing - seen
        for rel in deleted:
            self.db.execute("DELETE FROM indexed_files WHERE path=?", (rel,))
            self.db.execute("DELETE FROM nodes WHERE path=?", (rel,))
            self.db.execute("DELETE FROM edges WHERE path=?", (rel,))
        self.db.commit()
        return {"added": added, "changed": changed, "parsed": parsed, "skipped": skipped, "deleted": len(deleted)}

    def symbols(self, query: str = "", limit: int = 500) -> list[dict[str, Any]]:
        sql = "SELECT path,language,name,kind,start_line,end_line,parent FROM nodes"
        args: list[Any] = []
        if query:
            sql += " WHERE name LIKE ?"
            args.append("%" + query + "%")
        sql += " ORDER BY path,start_line LIMIT ?"
        args.append(max(1, min(limit, 5000)))
        keys = ("path", "language", "name", "kind", "start_line", "end_line", "parent")
        return [dict(zip(keys, row)) for row in self.db.execute(sql, args)]

    def calls(self, symbol: str = "", limit: int = 1000) -> list[dict[str, Any]]:
        sql = "SELECT path,caller,callee,line FROM edges"
        args: list[Any] = []
        if symbol:
            sql += " WHERE caller LIKE ? OR callee LIKE ?"
            args += ["%" + symbol + "%", "%" + symbol + "%"]
        sql += " ORDER BY path,line LIMIT ?"
        args.append(max(1, min(limit, 10000)))
        keys = ("path", "caller", "callee", "line")
        return [dict(zip(keys, row)) for row in self.db.execute(sql, args)]
