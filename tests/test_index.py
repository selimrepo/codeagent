from pathlib import Path
from codeagent.index import CodeIndex

def test_index_finds_python_symbols_and_text(tmp_path: Path) -> None:
    (tmp_path / "sample.py").write_text("class Engine:\n    def run(self):\n        return 'agent'\n", encoding="utf-8")
    index = CodeIndex(tmp_path)
    try:
        stats = index.index()
        assert stats["added"] == 1
        assert "Engine" in index.symbols()[0]["symbols"]
        assert index.search("agent")
    finally:
        index.close()
