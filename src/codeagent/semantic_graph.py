"""Cross-file symbol and type-aware call resolution layered over Tree-sitter.

This is conservative static resolution, not a compiler or full language-server type checker.
Ambiguous/dynamic calls are retained as unresolved instead of guessed.
"""
from __future__ import annotations
import re
import sqlite3
from pathlib import Path
from typing import Any
from .tree_index import TreeSitterIndex
from .lsp import LSPResolver

IMPORT_PATTERNS = {
    "python": [r"(?m)^\s*from\s+([\w.]+)\s+import\s+([\w, *]+)", r"(?m)^\s*import\s+([\w.]+)"],
    "java": [r"(?m)^\s*import\s+([\w.*]+);"],
    "kotlin": [r"(?m)^\s*import\s+([\w.*]+)"],
    "c_sharp": [r"(?m)^\s*using\s+([\w.]+);"],
    "typescript": [r"""(?m)^\s*import\s+.*?from\s+['"]([^'"]+)['"]"""],
    "tsx": [r"""(?m)^\s*import\s+.*?from\s+['"]([^'"]+)['"]"""],
    "javascript": [r"""(?m)^\s*import\s+.*?from\s+['"]([^'"]+)['"]"""],
    "rust": [r"(?m)^\s*use\s+([\w:]+)"],
    "go": [r"""(?m)^\s*import\s+(?:\w+\s+)?['"]([^'"]+)['"]"""],
}
TYPE_PATTERNS = [
    r"\b([A-Z][A-Za-z0-9_]*)\s+([a-z_][A-Za-z0-9_]*)\s*(?:=|;|,)",
    r"\b(?:const|let|var)\s+([a-z_][A-Za-z0-9_]*)\s*:\s*([A-Z][A-Za-z0-9_]*)",
    r"\b(?:const|let|var)\s+([a-z_][A-Za-z0-9_]*)\s*=\s*new\s+([A-Z][A-Za-z0-9_]*)",
    r"\b([a-z_][A-Za-z0-9_]*)\s*:\s*([A-Z][A-Za-z0-9_]*)",
    r"\b([a-z_][A-Za-z0-9_]*)\s*=\s*([A-Z][A-Za-z0-9_]*)\s*\(",
    r"\b(?:val|var|let|const)\s+([a-z_][A-Za-z0-9_]*)\s*=\s*([A-Z][A-Za-z0-9_]*)\s*\(",
    r"\b(?:val|var|let|const)\s+([a-z_][A-Za-z0-9_]*)\s*:\s*[\w.<>?]+?([A-Z][A-Za-z0-9_]*)",
    r"\b([A-Z][A-Za-z0-9_]*)\s*[*&]+\s*([a-z_][A-Za-z0-9_]*)",
    r"\bvar\s+([a-z_][A-Za-z0-9_]*)\s+\*?([A-Z][A-Za-z0-9_]*)",
]

class SemanticCallGraph:
    def __init__(self, workspace: Path):
        self.workspace = workspace.resolve()
        self.syntax = TreeSitterIndex(self.workspace)
        self.lsp = LSPResolver(self.workspace)
        self.db = sqlite3.connect(self.workspace / ".codeagent" / "semantic.sqlite3")
        self.db.execute("""CREATE TABLE IF NOT EXISTS semantic_edges(
            source_path TEXT, caller TEXT, callee TEXT, line INTEGER, target_path TEXT,
            target_symbol TEXT, resolution TEXT, confidence REAL,
            PRIMARY KEY(source_path,caller,callee,line,target_path,target_symbol))""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS imports(
            source_path TEXT, imported TEXT, PRIMARY KEY(source_path,imported))""")
        self.db.commit()

    def close(self) -> None:
        self.syntax.close()
        self.lsp.close()
        self.db.close()

    @staticmethod
    def _module_match(imported: str, target_path: str) -> bool:
        stem = imported.removesuffix(".*").replace("::", "/").replace(".", "/").lstrip("./")
        target = target_path.rsplit(".", 1)[0]
        return target.endswith(stem) or target.endswith(stem.split("/")[-1])

    def _source(self, rel: str) -> str:
        try:
            return (self.workspace / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def _imports(self, rel: str, language: str, source: str) -> set[str]:
        patterns = IMPORT_PATTERNS.get(language, [])
        found: set[str] = set()
        for pattern in patterns:
            for match in re.finditer(pattern, source):
                for group in match.groups():
                    for item in group.split(","):
                        clean = item.strip().split(" as ")[0].strip()
                        if clean and clean != "*":
                            found.add(clean)
        return found

    @staticmethod
    def _receiver_types(source: str) -> dict[str, str]:
        result: dict[str, str] = {}
        for pattern in TYPE_PATTERNS:
            for match in re.finditer(pattern, source):
                a, b = match.groups()
                if a[:1].isupper():
                    result[b] = a
                else:
                    result[a] = b
        return result

    def index(self) -> dict[str, int]:
        stats = self.syntax.index()
        symbols = self.syntax.symbols(limit=5000)
        calls = self.syntax.calls(limit=10000)
        by_name: dict[str, list[dict[str, Any]]] = {}
        language_by_path: dict[str, str] = {}
        sources: dict[str, str] = {}
        imports_by_file: dict[str, set[str]] = {}
        receivers: dict[str, dict[str, str]] = {}
        for symbol in symbols:
            by_name.setdefault(symbol["name"], []).append(symbol)
            language_by_path[symbol["path"]] = symbol["language"]
        self.db.execute("DELETE FROM semantic_edges")
        self.db.execute("DELETE FROM imports")
        for rel in {s["path"] for s in symbols} | {c["path"] for c in calls}:
            source = sources.setdefault(rel, self._source(rel))
            language = language_by_path.get(rel, "")
            imported = self._imports(rel, language, source)
            imports_by_file[rel] = imported
            receivers[rel] = self._receiver_types(source)
            self.db.executemany("INSERT OR IGNORE INTO imports VALUES(?,?)", [(rel, x) for x in imported])
        resolved = unresolved = ambiguous = lsp_resolved = 0
        for call in calls:
            rel, caller, callee, line = call["path"], call["caller"], call["callee"], call["line"]
            simple = callee.rsplit(".", 1)[-1].strip()
            lsp_locations = self.lsp.resolve(language_by_path.get(rel, ""), self.workspace / rel, line, callee)
            if len(lsp_locations) == 1:
                target = lsp_locations[0]
                self.db.execute("INSERT OR REPLACE INTO semantic_edges VALUES(?,?,?,?,?,?,?,?)",
                    (rel, caller, callee, line, target["path"],
                     f'{Path(target["path"]).stem}:{target["line"]}', "lsp_resolved", 1.0))
                resolved += 1
                lsp_resolved += 1
                continue
            if len(lsp_locations) > 1:
                self.db.execute("INSERT OR REPLACE INTO semantic_edges VALUES(?,?,?,?,?,?,?,?)",
                    (rel, caller, callee, line, None, None, "lsp_ambiguous", 0.0))
                ambiguous += 1
                continue
            candidates = by_name.get(simple, [])
            qualifier = callee.rsplit(".", 1)[0] if "." in callee else ""
            preferred: list[dict[str, Any]] = []
            enclosing = [item for item in symbols if item["path"] == rel and item["name"] == caller
                         and item["start_line"] <= line <= item["end_line"]]
            caller_scope = min(enclosing, key=lambda item: item["end_line"] - item["start_line"]) if enclosing else None
            owner = caller_scope["parent"] if caller_scope else ""
            if qualifier in {"this", "self", "Self"}:
                preferred = [x for x in candidates if x["path"] == rel and x["parent"] == owner]
            elif qualifier:
                receiver_type = receivers.get(rel, {}).get(qualifier)
                if receiver_type:
                    preferred = [x for x in candidates if x["parent"] == receiver_type]
            elif owner:
                preferred = [x for x in candidates if x["path"] == rel and x["parent"] == owner]
            if not preferred:
                imports = imports_by_file.get(rel, set())
                imported_names = {x.rsplit(".", 1)[-1].split("::")[-1] for x in imports}
                imported_paths = [x for x in candidates if any(
                    self._module_match(i, x["path"]) or i.endswith("." + simple) for i in imports)]
                if imported_paths:
                    preferred = imported_paths
                elif imported_names and simple in imported_names:
                    preferred = candidates
            if not preferred:
                same_file = [x for x in candidates if x["path"] == rel]
                preferred = same_file or (candidates if len(candidates) == 1 else [])
            if len(preferred) == 1:
                target = preferred[0]
                self.db.execute("INSERT OR REPLACE INTO semantic_edges VALUES(?,?,?,?,?,?,?,?)",
                    (rel, caller, callee, line, target["path"],
                     f'{target["parent"]}::{target["name"]}', "resolved", 0.9 if target["path"] == rel else 0.78))
                resolved += 1
            elif len(preferred) > 1:
                self.db.execute("INSERT OR REPLACE INTO semantic_edges VALUES(?,?,?,?,?,?,?,?)",
                    (rel, caller, callee, line, None, None, "ambiguous", 0.0))
                ambiguous += 1
            else:
                self.db.execute("INSERT OR REPLACE INTO semantic_edges VALUES(?,?,?,?,?,?,?,?)",
                    (rel, caller, callee, line, None, None, "unresolved", 0.0))
                unresolved += 1
        self.db.commit()
        return stats | {"symbols": len(symbols), "calls": len(calls), "resolved": resolved,
                        "ambiguous": ambiguous, "unresolved": unresolved, "lsp_resolved": lsp_resolved,
                        "lsp_servers": len(self.lsp.clients), "lsp_disabled_languages": sorted(self.lsp.disabled)}

    def calls(self, symbol: str = "", limit: int = 2000) -> list[dict[str, Any]]:
        sql = "SELECT source_path,caller,callee,line,target_path,target_symbol,resolution,confidence FROM semantic_edges"
        args: list[Any] = []
        if symbol:
            sql += " WHERE caller LIKE ? OR callee LIKE ? OR target_symbol LIKE ?"
            args.extend([f"%{symbol}%"] * 3)
        sql += " ORDER BY source_path,line LIMIT ?"
        args.append(max(1, min(limit, 10000)))
        keys = ("source_path", "caller", "callee", "line", "target_path", "target_symbol", "resolution", "confidence")
        return [dict(zip(keys, row)) for row in self.db.execute(sql, args)]

    def symbols(self, query: str = "", limit: int = 1000) -> list[dict[str, Any]]:
        return self.syntax.symbols(query, limit)
