"""Platform-specific desktop entry point."""
import os


def main() -> None:
    if os.name == "nt":
        from .tk_gui import main as desktop_main
    else:
        from .gui import main as desktop_main
    desktop_main()


if __name__ == "__main__":
    main()
