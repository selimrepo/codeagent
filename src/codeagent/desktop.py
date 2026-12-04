"""Cross-platform Codex-style desktop entry point."""


def main() -> None:
    # One desktop experience on Windows and Linux; no GTK/MSYS2 split.
    from .codex_ui import main as desktop_main
    desktop_main()


if __name__ == "__main__":
    main()
