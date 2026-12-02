"""Typer CLI."""
import asyncio
from pathlib import Path
import typer
from rich.console import Console
from rich.panel import Panel
from .agent import Agent
from .config import Settings

app = typer.Typer(no_args_is_help=True, help="Local-first software engineering agent")
console = Console()

@app.command()
def run(task: str = typer.Argument(...), workspace: Path = typer.Option(Path.cwd(), "--workspace", "-w"),
        allow_write: bool = typer.Option(False, "--allow-write"),
        allow_shell: bool = typer.Option(False, "--allow-shell"),
        max_steps: int = typer.Option(12, min=1, max=50)) -> None:
    """Run a bounded agent session."""
    settings = Settings(workspace=workspace, allow_write=allow_write, allow_shell=allow_shell, max_steps=max_steps)
    async def execute() -> str:
        agent = Agent(settings)
        try:
            return await agent.run(task)
        finally:
            await agent.close()
    try:
        console.print(Panel(asyncio.run(execute()), title="CodeAgent"))
    except (ValueError, RuntimeError) as exc:
        console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(code=1) from exc

if __name__ == "__main__":
    app()
