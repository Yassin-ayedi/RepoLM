import json
from dataclasses import dataclass, field

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from ollama_client import ask_for_json
from analyzer import ProjectGraph

console = Console()


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class ChapterPlan:
    number:       int
    title:        str
    files:        list[str]
    key_functions: list[str]
    why_here:     str          # why this chapter comes at this position
    receives_from: str | None  # what data/context comes from previous chapter
    passes_to:    str | None   # what this chapter produces for the next


@dataclass
class BookPlan:
    repo_name: str
    chapters:  list[ChapterPlan] = field(default_factory=list)

    def summary(self):
        console.print(f"\n[bold cyan]Book plan — {self.repo_name}[/bold cyan]\n")
        table = Table(border_style="cyan", show_lines=True)
        table.add_column("Ch.", style="dim",  width=4)
        table.add_column("Title", style="bold white")
        table.add_column("Files", style="cyan")
        table.add_column("Why here", style="dim")

        for ch in self.chapters:
            table.add_row(
                str(ch.number),
                ch.title,
                "\n".join(ch.files),
                ch.why_here[:80] + ("..." if len(ch.why_here) > 80 else ""),
            )
        console.print(table)


# ── Prompt ────────────────────────────────────────────────────────────────────

PLAN_PROMPT = """
You are a senior software engineer. Your job is to read the structure of a codebase
and produce an educational book plan — a sequence of chapters that teaches the project
to someone who has never seen it before.

CRITICAL RULES:
- Order chapters by LOGIC and CAUSALITY, not by filename or alphabetical order
- Each chapter = one logical concept or pipeline stage, not one file
- Multiple files can belong to the same chapter if they serve the same idea
- The first chapter must be the entry point — where execution begins
- Each chapter must build on the previous one — no forward references
- Think like a teacher, not a documentarian

HERE IS THE PROJECT STRUCTURE:
{project_summary}

Return ONLY a JSON array. No explanation, no markdown, no preamble. Just the array.

Each item must have exactly these keys:
{{
  "number": 1,
  "title": "short human title for this chapter",
  "files": ["file1.py", "file2.py"],
  "key_functions": ["function_name()", "ClassName.method()"],
  "why_here": "one sentence explaining why this chapter comes at this position in the story",
  "receives_from": "what data or context arrives from the previous chapter, or null if first",
  "passes_to": "what this chapter produces and hands to the next chapter, or null if last"
}}
""".strip()


# ── Core function ─────────────────────────────────────────────────────────────

def plan_book(graph: ProjectGraph, repo_name: str) -> BookPlan:
    """
    LLM Call #1.
    Takes the project graph and asks Qwen3 to produce an ordered chapter plan.
    Uses thinking mode — this is the reasoning-heavy step.
    """
    console.print("\n[bold]Planning book structure...[/bold]")
    console.print("[dim]Thinking mode ON — this may take 30–60 seconds[/dim]\n")

    project_summary = graph.to_llm_summary()
    prompt          = PLAN_PROMPT.format(project_summary=project_summary)

    raw = ask_for_json(prompt, think=True, debug=True)

    # Normalise — model might return a dict with a key, or a bare list
    if isinstance(raw, dict):
        # try common wrapper keys
        for key in ("chapters", "book", "plan", "result"):
            if key in raw and isinstance(raw[key], list):
                raw = raw[key]
                break

    if not isinstance(raw, list):
        raise ValueError(f"Story planner expected a JSON array, got: {type(raw)}\n{raw}")

    chapters = []
    for item in raw:
        chapters.append(ChapterPlan(
            number        = int(item.get("number", len(chapters) + 1)),
            title         = item.get("title", "Untitled"),
            files         = item.get("files", []),
            key_functions = item.get("key_functions", []),
            why_here      = item.get("why_here", ""),
            receives_from = item.get("receives_from"),
            passes_to     = item.get("passes_to"),
        ))

    book = BookPlan(repo_name=repo_name, chapters=chapters)

    console.print(f"[green]✓[/green] Planned [bold]{len(chapters)}[/bold] chapters")
    return book


# ── Quick test ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from ingestion import ingest
    from analyzer  import analyze

    TEST_URL = "https://github.com/karpathy/micrograd"

    manifest = ingest(TEST_URL)
    graph    = analyze(manifest)
    book     = plan_book(graph, manifest.repo_name)

    book.summary()

    console.print("\n[bold cyan]Full chapter details:[/bold cyan]")
    for ch in book.chapters:
        console.print(Panel(
            f"[dim]Files:[/dim] {', '.join(ch.files)}\n"
            f"[dim]Key functions:[/dim] {', '.join(ch.key_functions)}\n"
            f"[dim]Why here:[/dim] {ch.why_here}\n"
            f"[dim]Receives:[/dim] {ch.receives_from or '—'}\n"
            f"[dim]Passes to:[/dim] {ch.passes_to or '—'}",
            title=f"[bold]Ch.{ch.number} — {ch.title}[/bold]",
            border_style="cyan",
        ))

    console.print("\n[bold green]Story planning complete.[/bold green]\n")