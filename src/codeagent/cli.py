"""Typer CLI for the CodeAgent engineering platform."""
import asyncio
import json
import subprocess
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
        allow_write: bool = typer.Option(False, "--allow-write"), allow_shell: bool = typer.Option(False, "--allow-shell"),
        max_steps: int = typer.Option(20, min=1, max=80)):
    settings = Settings(workspace=workspace, allow_write=allow_write, allow_shell=allow_shell, max_steps=max_steps)
    async def execute():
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
def build_sandbox():
    root = Path(__file__).resolve().parents[2]
    dockerfile = root / "docker" / "sandbox.Dockerfile"
    result = subprocess.run(["docker", "build", "-t", "codeagent-sandbox:py312", "-f", str(dockerfile), str(root)],
                            capture_output=True, text=True, check=False)
    console.print(result.stdout)
    if result.returncode:
        console.print(f"[red]{result.stderr}[/red]")
        raise typer.Exit(code=result.returncode)
    console.print("[green]Sandbox image built[/green]")

@app.command()
def index(workspace: Path = typer.Option(Path.cwd(), "--workspace", "-w"),
          tree_sitter: bool = typer.Option(True, "--tree-sitter/--legacy")):
    from .index import CodeIndex
    db = CodeIndex(workspace)
    try:
        console.print({"lexical": db.index(), "database": str(db.db_path)})
    finally:
        db.close()
    if tree_sitter:
        from .tree_index import TreeSitterIndex
        graph = TreeSitterIndex(workspace)
        try:
            console.print({"tree_sitter": graph.index(), "symbols": len(graph.symbols()), "call_edges": len(graph.calls())})
        finally:
            graph.close()

@app.command()
def graph(workspace: Path = typer.Option(Path.cwd(), "--workspace", "-w"),
          symbol: str = typer.Option("", "--symbol"), limit: int = typer.Option(500, min=1, max=5000)):
    from .tree_index import TreeSitterIndex
    db = TreeSitterIndex(workspace)
    try:
        db.index()
        console.print_json(json.dumps({"symbols": db.symbols(symbol, limit), "calls": db.calls(symbol, limit)}, ensure_ascii=False))
    finally:
        db.close()

@app.command()
def mcp(workspace: Path = typer.Option(Path.cwd(), "--workspace", "-w"),
        allow_write: bool = typer.Option(False, "--allow-write"), allow_shell: bool = typer.Option(False, "--allow-shell")):
    """Start MCP stdio server for IDE clients. Keep stdout reserved for protocol messages."""
    from .mcp_server import serve
    serve(workspace, allow_write, allow_shell)

@app.command()
def worktree(action: str = typer.Argument(...), workspace: Path = typer.Option(Path.cwd(), "--workspace", "-w"),
             task: str = typer.Option("", "--task"), task_id: str = typer.Option("", "--id"),
             message: str = typer.Option("CodeAgent checkpoint", "--message"),
             checkpoint: int = typer.Option(-1, "--checkpoint")):
    from .worktrees import WorktreeManager
    manager = WorktreeManager(workspace)
    if action == "create":
        result = manager.create(task or "CodeAgent task")
    elif action == "checkpoint":
        result = manager.checkpoint(task_id, message)
    elif action == "rollback":
        result = manager.rollback(task_id, checkpoint)
    elif action == "list":
        result = manager.list()
    elif action == "remove":
        result = manager.remove(task_id)
    else:
        raise typer.BadParameter("action: create|checkpoint|rollback|list|remove")
    console.print_json(json.dumps(result, ensure_ascii=False))

@app.command()
def patch(action: str = typer.Argument(...), workspace: Path = typer.Option(Path.cwd(), "--workspace", "-w"),
          patch_id: str = typer.Option("", "--id"), diff_file: Path | None = typer.Option(None, "--diff-file"),
          approve: bool = typer.Option(False, "--approve")):
    """Stage and preview unified diffs; apply requires --approve."""
    from .patch_engine import PatchEngine
    engine = PatchEngine(workspace)
    if action == "stage":
        if diff_file is None:
            raise typer.BadParameter("--diff-file is required for stage")
        result = engine.stage(diff_file.read_text(encoding="utf-8"))
    elif action == "preview":
        result = engine.preview(patch_id)
    elif action == "apply":
        result = engine.apply(patch_id, approved=approve)
    else:
        raise typer.BadParameter("action: stage|preview|apply")
    console.print_json(json.dumps(result, ensure_ascii=False))

@app.command()
def orchestrate(action: str = typer.Argument(...), workspace: Path = typer.Option(Path.cwd(), "--workspace", "-w"),
                role: str = typer.Option("architect", "--role"), title: str = typer.Option("", "--title"),
                task_id: str = typer.Option("", "--id"), dependency: list[str] = typer.Option([], "--depends-on"),
                status: str = typer.Option("", "--status"), result: str = typer.Option("", "--result")):
    """Manage persisted Architect/Developer/Tester/Reviewer/Debugger task states."""
    from .orchestrator import MultiAgentOrchestrator
    engine = MultiAgentOrchestrator(workspace / ".codeagent")
    try:
        if action == "create":
            output = engine.create(role, title or role, dependencies=dependency)
        elif action == "ready":
            output = engine.ready()
        elif action == "list":
            output = engine.list()
        elif action == "graph":
            nodes = engine.list()
            output = {"nodes": nodes, "edges": [{"from": dep, "to": node["id"]}
                       for node in nodes for dep in node["dependencies"]]}
        elif action == "show":
            output = engine.get(task_id)
        elif action == "transition":
            if not status:
                raise typer.BadParameter("--status is required")
            output = engine.transition(task_id, status, {"note": result} if result else None)
        else:
            raise typer.BadParameter("action: create|ready|list|graph|show|transition")
        console.print_json(json.dumps(output, ensure_ascii=False))
    finally:
        engine.close()

@app.command()
def semantic_graph(workspace: Path = typer.Option(Path.cwd(), "--workspace", "-w"),
                   symbol: str = typer.Option("", "--symbol"), limit: int = typer.Option(1000, min=1, max=10000)):
    """Build and query the cross-file conservative type-aware call graph."""
    from .semantic_graph import SemanticCallGraph
    graph = SemanticCallGraph(workspace)
    try:
        stats = graph.index()
        console.print_json(json.dumps({"stats": stats, "calls": graph.calls(symbol, limit)}, ensure_ascii=False))
    finally:
        graph.close()

@app.command()
def engineering(action: str = typer.Argument(..., help="run|resume|status"),
                task: str = typer.Argument(""),
                workspace: Path = typer.Option(Path.cwd(), "--workspace", "-w"),
                run_id: str = typer.Option("", "--id"),
                approve_patch: bool = typer.Option(False, "--approve-patch"),
                allow_write: bool = typer.Option(False, "--allow-write"),
                allow_shell: bool = typer.Option(False, "--allow-shell"),
                test_command: str = typer.Option("", "--test-command"),
                max_iterations: int = typer.Option(2, min=1, max=4)):
    """Run the Architect→Developer→Tester+Reviewer→Debugger lifecycle."""
    from .engineering import EngineeringPipeline
    settings = Settings(workspace=workspace, allow_write=allow_write, allow_shell=allow_shell)
    async def execute():
        pipeline = EngineeringPipeline(settings)
        try:
            if action == "run":
                if not task:
                    raise typer.BadParameter("Task text is required for run")
                return await pipeline.run(task, test_command=test_command, max_iterations=max_iterations)
            if action == "resume":
                if not run_id:
                    raise typer.BadParameter("--id is required for resume")
                return await pipeline.resume(run_id, approve_patch=approve_patch)
            if action == "status":
                if not run_id:
                    raise typer.BadParameter("--id is required for status")
                return pipeline.status(run_id)
            raise typer.BadParameter("action must be run, resume or status")
        finally:
            await pipeline.close()
    try:
        console.print_json(json.dumps(asyncio.run(execute()), ensure_ascii=False))
    except (ValueError, RuntimeError, TimeoutError, PermissionError) as exc:
        console.print(f"[red]Engineering workflow error:[/red] {exc}")
        raise typer.Exit(code=1) from exc

@app.command()
def eval_record(workspace: Path = typer.Option(Path.cwd(), "--workspace", "-w"),
                task: str = typer.Option(..., "--task"), agent: str = typer.Option(..., "--agent"),
                success: bool = typer.Option(False, "--success/--failure"),
                tests_passed: int = typer.Option(0, min=0), tests_failed: int = typer.Option(0, min=0),
                coverage: float | None = typer.Option(None, min=0, max=100),
                regressions: int | None = typer.Option(None, min=0), duration: float = typer.Option(0.0, min=0)):
    """Record measured run outcomes; provide only metrics backed by actual evidence."""
    from .evaluation import EvaluationEngine
    engine = EvaluationEngine(workspace / ".codeagent")
    try:
        result = engine.record(task=task, agent=agent, success=success, tests_passed=tests_passed,
                               tests_failed=tests_failed, coverage=coverage, regressions=regressions,
                               duration=duration)
        console.print_json(json.dumps(result, ensure_ascii=False))
    finally:
        engine.close()

@app.command()
def eval_report(workspace: Path = typer.Option(Path.cwd(), "--workspace", "-w"),
                agent: str = typer.Option("", "--agent")):
    from .evaluation import EvaluationEngine
    engine = EvaluationEngine(workspace / ".codeagent")
    try:
        console.print_json(json.dumps(engine.report(agent or None), ensure_ascii=False))
    finally:
        engine.close()

@app.command()
def models():
    """Probe the five configured OpenAI-compatible model endpoints."""
    from .model_profiles import probe_all
    try:
        results = asyncio.run(probe_all(Settings()))
    except (ValueError, RuntimeError) as exc:
        console.print(f"[red]Model profile error:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    console.print_json(json.dumps({"profiles": results}, ensure_ascii=False))
    if not all(item["ok"] and item.get("model_visible", True) for item in results):
        raise typer.Exit(code=1)


@app.command()
def autonomous(action: str = typer.Argument(..., help="baseline|regress|merge"),
               workspace: Path = typer.Option(Path.cwd(), "--workspace", "-w"),
               task_id: str = typer.Option("", "--id"),
               test_command: str = typer.Option("", "--test-command"),
               approve_merge: bool = typer.Option(False, "--approve-merge")):
    """Capture test baseline, detect regressions in a task worktree, and merge only after approval."""
    from .autonomous_workspace import AutonomousWorkspace
    engine = AutonomousWorkspace(workspace)
    try:
        if action == "baseline":
            if not test_command:
                raise typer.BadParameter("--test-command is required for baseline")
            output = engine.capture_baseline(test_command)
        elif action == "regress":
            if not task_id:
                raise typer.BadParameter("--id is required for regress")
            output = engine.regression_report(task_id)
        elif action == "merge":
            if not task_id:
                raise typer.BadParameter("--id is required for merge")
            output = engine.merge(task_id, approved=approve_merge)
        else:
            raise typer.BadParameter("action must be baseline, regress or merge")
        console.print_json(json.dumps(output, ensure_ascii=False))
        if action == "regress" and not output.get("regression_free", False):
            raise typer.Exit(code=2)
    except (ValueError, RuntimeError, PermissionError, FileNotFoundError, TimeoutError) as exc:
        console.print(f"[red]Autonomous workspace error:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    finally:
        engine.worktrees  # Keep manager state available for the command lifetime.


if __name__ == "__main__":
    app()
