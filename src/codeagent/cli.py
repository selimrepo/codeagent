"""Typer CLI."""
import asyncio
from pathlib import Path
import subprocess
import typer
from rich.console import Console
from rich.panel import Panel
from .agent import Agent
from .config import Settings

app = typer.Typer(no_args_is_help=True, help="Local-first software engineering agent")
console = Console()

@app.command()
def run(task: str = typer.Argument(...), workspace: Path = typer.Option(Path.cwd(), "--workspace", "-w"),
        allow_write: bool = typer.Option(False, "--allow-write", help="Permit agent file writes"),
        allow_shell: bool = typer.Option(False, "--allow-shell", help="Permit Docker sandbox command execution"),
        max_steps: int = typer.Option(20, min=1, max=80)) -> None:
    """Run a multi-stage engineering task."""
    settings = Settings(workspace=workspace, allow_write=allow_write, allow_shell=allow_shell, max_steps=max_steps)
    async def execute() -> str:
        agent = Agent(settings)
        try:
            return await agent.run(task)
        finally:
            await agent.close()
    try:
        console.print(Panel(asyncio.run(execute()), title="CodeAgent"))
    except (ValueError, RuntimeError, TimeoutError) as exc:
        console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(code=1) from exc

@app.command()
def build_sandbox() -> None:
    """Build the default hardened sandbox image."""
    root = Path(__file__).resolve().parents[2]
    dockerfile = root / "docker" / "sandbox.Dockerfile"
    result = subprocess.run(["docker", "build", "-t", "codeagent-sandbox:py312", "-f", str(dockerfile), str(root)],
                           capture_output=True, text=True, check=False)
    console.print(result.stdout)
    if result.returncode:
        console.print(f"[red]{result.stderr}[/red]")
        raise typer.Exit(code=result.returncode)
    console.print("[green]Sandbox image built: codeagent-sandbox:py312[/green]")

@app.command()
def index(workspace: Path = typer.Option(Path.cwd(), "--workspace", "-w")) -> None:
    """Build or update the local code index."""
    from .index import CodeIndex
    db = CodeIndex(workspace)
    try:
        console.print(db.index())
        console.print(f"Indexed database: {db.db_path}")
    finally:
        db.close()

if __name__ == "__main__":
    app()
