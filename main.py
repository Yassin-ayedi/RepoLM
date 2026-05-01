import sys
import os
import webbrowser
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule

from ingestion    import ingest
from analyzer     import analyze
from story_planner import plan_book
from content_gen  import generate_all_chapters
from renderer     import render_book

console = Console()


def run(repo_url: str, open_browser: bool = True):
    """
    Full pipeline: GitHub URL → interactive HTML book.

    1. Ingest   — clone repo, build file manifest
    2. Analyze  — extract imports, functions, entry points
    3. Plan     — LLM #1: produce ordered chapter plan
    4. Generate — LLM #2: generate content for each chapter
    5. Render   — write interactive HTML book to /output
    """

    console.print(Rule("[bold cyan]RepoTeach[/bold cyan]"))
    console.print(Panel(
        f"[bold]Repo:[/bold] {repo_url}\n"
        f"[dim]Pipeline: ingest → analyze → plan → generate → render[/dim]",
        border_style="cyan"
    ))

    # ── Step 1: Ingest ────────────────────────────────────────────────────────
    console.print(Rule("[dim]Step 1 — Ingestion[/dim]"))
    manifest = ingest(repo_url)

    if not manifest.files:
        console.print("[red]No source files found in this repo. Exiting.[/red]")
        return

    # ── Step 2: Analyze ───────────────────────────────────────────────────────
    console.print(Rule("[dim]Step 2 — Analysis[/dim]"))
    graph = analyze(manifest)

    # ── Step 3: Plan ──────────────────────────────────────────────────────────
    console.print(Rule("[dim]Step 3 — Story Planning (LLM)[/dim]"))
    book = plan_book(graph, manifest.repo_name)
    book.summary()

    # ── Step 4: Generate ──────────────────────────────────────────────────────
    console.print(Rule("[dim]Step 4 — Content Generation (LLM)[/dim]"))
    contents = generate_all_chapters(book, manifest)

    # ── Step 5: Render ────────────────────────────────────────────────────────
    console.print(Rule("[dim]Step 5 — Rendering[/dim]"))
    render_book(book, contents)

    # ── Done ──────────────────────────────────────────────────────────────────
    index_path = os.path.abspath(os.path.join("output", "index.html"))

    console.print(Rule())
    console.print(Panel(
        f"[bold green]Done![/bold green]\n\n"
        f"[dim]Book:[/dim]     output/index.html\n"
        f"[dim]Chapters:[/dim] {len(contents)}\n"
        f"[dim]Repo:[/dim]     {manifest.repo_name}",
        border_style="green"
    ))

    if open_browser:
        webbrowser.open(f"file://{index_path}")


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    if len(sys.argv) < 2:
        console.print("[bold red]Usage:[/bold red] python main.py <github_url>")
        console.print("[dim]Example: python main.py https://github.com/karpathy/micrograd[/dim]")
        sys.exit(1)

    url = sys.argv[1].strip()

    if not url.startswith("http"):
        console.print(f"[red]Invalid URL: {url}[/red]")
        sys.exit(1)

    run(url)