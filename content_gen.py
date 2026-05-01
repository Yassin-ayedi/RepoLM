import json
from dataclasses import dataclass, field

from rich.console import Console
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn

from ollama_client import ask_for_json
from ingestion import RepoManifest
from story_planner import BookPlan, ChapterPlan

console = Console()

MAX_CODE_LINES = 300  # max lines of code to send per file to the LLM


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class CodeRef:
    label:      str    # e.g. "extract_keypoints()"
    file:       str    # e.g. "pose_estimator.py"
    line_start: int
    line_end:   int
    tooltip:    str    # explanation shown on hover


@dataclass
class ConceptRef:
    term:  str   # e.g. "heatmaps"
    popup: str   # explanation shown in hover popup


@dataclass
class Section:
    heading:      str
    prose:        str
    code_refs:    list[CodeRef]    = field(default_factory=list)
    concept_refs: list[ConceptRef] = field(default_factory=list)


@dataclass
class Lab:
    number: int
    type:   str   # "Reading" | "Tracing" | "Reasoning"
    title:  str
    body:   str
    goal:   str


@dataclass
class ChapterContent:
    chapter:       int
    title:         str
    concept:       str           # opening paragraph — why this chapter exists
    why_approach:  str           # why this design was chosen over alternatives
    sections:      list[Section] = field(default_factory=list)
    data_flow:     dict          = field(default_factory=dict)
    labs:          list[Lab]     = field(default_factory=list)
    summary:       list[str]     = field(default_factory=list)
    files_content: dict[str, str] = field(default_factory=dict)  # raw code for panel


# ── Prompt ────────────────────────────────────────────────────────────────────

CHAPTER_PROMPT = """
You are a senior engineer doing a live code walkthrough for a developer who wrote this code
but does not understand it. Your job is NOT to write documentation. Your job is to TEACH
every single piece of code line by line, function by function, pattern by pattern.

THE GOLDEN RULE: every function, every method, every important line of code MUST be
referenced as a code_ref. If a function exists in the code and is NOT in code_refs,
you have failed. The reader cannot click on it, cannot see it highlighted, cannot
understand it. EVERY function = ONE code_ref entry. No exceptions.

THE SECOND RULE: every technical term, library name, design pattern, language feature,
or concept that a mid-level developer might not know MUST be a concept_ref with a full
explanation from scratch. useState, useEffect, async/await, decorators, middleware,
heatmaps, tensors, ORM, JWT — all of these need concept_refs.

THE THIRD RULE: prose must be dense and specific. Never write "this function handles X".
Write "the handleSubmit() function first validates that role is not empty, then calls
getCurrentUser() to fetch the authenticated user from the session, then builds a payload
object containing role, questionCount, and selectedTypes, and finally calls
api.generateInterview(payload) which hits the /api/interview POST endpoint."
Name the variables. Name the values. Describe the exact steps.

CHAPTER INFO:
Title: {title}
Position: Chapter {number} of {total}
Files: {files}
Key functions: {key_functions}
Receives from previous chapter: {receives_from}
Passes to next chapter: {passes_to}
Why this chapter comes here: {why_here}

CODE — you must cover EVERY function and EVERY important line:
{code_blocks}

SECTION STRATEGY:
- Create one section per FILE if the chapter has multiple files
- Within each file section, create subsections for each logical group of functions
- Every function in the file = one code_ref entry in that section
- Do not skip any function, even small helpers

Return ONLY valid JSON. No markdown fences, no preamble, no explanation outside JSON.

{{
  "concept": "5-7 sentences of flowing prose. Answer: what is this chapter about, what problem does it solve, why does this problem exist in this specific project, what is the mechanism used to solve it, and what does it produce for the next chapter. Be specific to this codebase — not generic.",

  "why_approach": "3-5 sentences. What is the naive way to do this, why does the naive way fail or create problems, what specific decision was made instead, and what production problem does this decision prevent.",

  "sections": [
    {{
      "heading": "name of the file or logical group being explained in this section",
      "prose": "6-10 sentences. Walk through every function in this section step by step. For EACH function: use its exact name like someFunction() as a clickable reference, describe what it receives, what it does internally step by step, what it returns, and what breaks if it is wrong. Name actual variable names and values from the code. Never be vague.",
      "code_refs": [
        {{
          "label": "exactFunctionName() — use the EXACT name from the code",
          "file": "exact/path/to/file.py",
          "line_start": 1,
          "line_end": 1,
          "tooltip": "3-4 sentences: step-by-step what this function does, what its inputs and outputs are, why it was written this way, and what breaks if it returns wrong data or throws an error"
        }}
      ],
      "concept_refs": [
        {{
          "term": "exact technical term as written in the prose",
          "popup": "3-4 sentences from scratch: what this concept is, why it exists, how it works in this specific context, and an analogy if helpful. Never assume prior knowledge."
        }}
      ]
    }}
  ],

  "data_flow": {{
    "receives": "specific types, variable names, and shapes — e.g. PIL.Image RGB array shape (H,W,3)",
    "produces": "specific types, variable names, and shapes — e.g. dict with keys keypoints, silhouette, body_mask"
  }},

  "labs": [
    {{
      "number": 1,
      "type": "Reading",
      "title": "concise lab title",
      "body": "3-4 sentences. Name a specific function and file. Ask a specific question about what it does, what a specific variable contains, or why a specific line exists. The reader must open the file and read it to answer.",
      "goal": "one sentence: what specific understanding does this build?"
    }},
    {{
      "number": 2,
      "type": "Tracing",
      "title": "concise lab title",
      "body": "3-4 sentences. Give a specific input value. Ask the reader to trace it through 2-3 named functions and state what the value is at each step. Be concrete.",
      "goal": "one sentence goal"
    }},
    {{
      "number": 3,
      "type": "Reasoning",
      "title": "concise lab title",
      "body": "3-4 sentences. Describe a specific production failure scenario. Name the function that would fail, what wrong value it would return, and ask the reader to identify where downstream the symptom would first appear.",
      "goal": "one sentence goal"
    }}
  ],

  "summary": [
    "specific takeaway about a named function or pattern — not generic advice",
    "specific takeaway about a named function or pattern",
    "specific takeaway about a named function or pattern",
    "specific takeaway about a named function or pattern"
  ]
}}
""".strip()


# ── Helper: extract relevant code for a chapter ───────────────────────────────

def _extract_code_blocks(chapter: ChapterPlan, manifest: RepoManifest) -> dict[str, str]:
    """
    Pull the relevant code from each file in the chapter.
    We don't send the entire file — just enough for the LLM to understand it.
    For large files, we send the first MAX_CODE_LINES lines.
    """
    blocks = {}
    for filepath in chapter.files:
        file_entry = manifest.get_file(filepath)
        if not file_entry:
            continue
        lines = file_entry.content.split("\n")
        if len(lines) > MAX_CODE_LINES:
            # Take the first MAX_CODE_LINES lines + a note
            truncated = lines[:MAX_CODE_LINES]
            truncated.append(f"\n# ... ({len(lines) - MAX_CODE_LINES} more lines truncated)")
            blocks[filepath] = "\n".join(truncated)
        else:
            blocks[filepath] = file_entry.content
    return blocks


def _format_code_for_prompt(code_blocks: dict[str, str]) -> str:
    """Format code blocks as a readable string for the prompt."""
    parts = []
    for filepath, code in code_blocks.items():
        parts.append(f"=== {filepath} ===\n{code}\n")
    return "\n".join(parts)


# ── Core function ─────────────────────────────────────────────────────────────

def generate_chapter(
    chapter:  ChapterPlan,
    book:     BookPlan,
    manifest: RepoManifest,
) -> ChapterContent:
    """
    LLM Call #2 — once per chapter.
    Sends the chapter plan + relevant code to Qwen3.
    Returns structured ChapterContent ready for the renderer.
    Thinking mode OFF — we want fluent prose, not deep reasoning here.
    """
    total         = len(book.chapters)
    code_blocks   = _extract_code_blocks(chapter, manifest)
    code_str      = _format_code_for_prompt(code_blocks)

    # Find next/prev chapter for context
    prev = next((c for c in book.chapters if c.number == chapter.number - 1), None)
    nxt  = next((c for c in book.chapters if c.number == chapter.number + 1), None)

    prompt = CHAPTER_PROMPT.format(
        title         = chapter.title,
        number        = chapter.number,
        total         = total,
        files         = ", ".join(chapter.files),
        key_functions = ", ".join(chapter.key_functions),
        receives_from = chapter.receives_from or "nothing — this is the first chapter",
        passes_to     = chapter.passes_to or "nothing — this is the last chapter",
        why_here      = chapter.why_here,
        code_blocks   = code_str,
    )

    raw = ask_for_json(prompt, think=False, debug=False)

    # Parse sections
    sections = []
    for s in raw.get("sections", []):
        code_refs = [
            CodeRef(
                label      = r.get("label", ""),
                file       = r.get("file", ""),
                line_start = int(r.get("line_start", 1)),
                line_end   = int(r.get("line_end", 1)),
                tooltip    = r.get("tooltip", ""),
            )
            for r in s.get("code_refs", [])
        ]
        concept_refs = [
            ConceptRef(term=c.get("term", ""), popup=c.get("popup", ""))
            for c in s.get("concept_refs", [])
        ]
        sections.append(Section(
            heading      = s.get("heading", ""),
            prose        = s.get("prose", ""),
            code_refs    = code_refs,
            concept_refs = concept_refs,
        ))

    # Parse labs
    labs = [
        Lab(
            number = int(l.get("number", i + 1)),
            type   = l.get("type", "Reading"),
            title  = l.get("title", ""),
            body   = l.get("body", ""),
            goal   = l.get("goal", ""),
        )
        for i, l in enumerate(raw.get("labs", []))
    ]

    return ChapterContent(
        chapter       = chapter.number,
        title         = chapter.title,
        concept       = raw.get("concept", ""),
        why_approach  = raw.get("why_approach", ""),
        sections      = sections,
        data_flow     = raw.get("data_flow", {}),
        labs          = labs,
        summary       = raw.get("summary", []),
        files_content = code_blocks,
    )


def generate_all_chapters(book: BookPlan, manifest: RepoManifest) -> list[ChapterContent]:
    """
    Generate content for every chapter in the book plan.
    Shows a progress bar while running.
    """
    console.print(f"\n[bold]Generating {len(book.chapters)} chapters...[/bold]\n")
    contents = []

    with Progress(
        SpinnerColumn(),
        TextColumn("[cyan]{task.description}"),
        BarColumn(),
        TextColumn("[dim]{task.completed}/{task.total}[/dim]"),
    ) as progress:
        task = progress.add_task("Generating chapters", total=len(book.chapters))

        for chapter in book.chapters:
            progress.update(task, description=f"Ch.{chapter.number} — {chapter.title}")
            content = generate_chapter(chapter, book, manifest)
            contents.append(content)
            progress.advance(task)

    console.print(f"[green]✓[/green] Generated [bold]{len(contents)}[/bold] chapters")
    return contents


# ── Quick test ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from ingestion    import ingest
    from analyzer     import analyze

    TEST_URL = "https://github.com/karpathy/micrograd"

    manifest = ingest(TEST_URL)
    graph    = analyze(manifest)

    from story_planner import plan_book
    book = plan_book(graph, manifest.repo_name)

    # Generate only chapter 1 for the test
    console.print("\n[bold]Generating chapter 1 only for test...[/bold]")
    ch1 = generate_chapter(book.chapters[0], book, manifest)

    console.print(Panel(ch1.concept, title=f"[bold]Ch.1 — {ch1.title} — Concept[/bold]", border_style="cyan"))

    if ch1.sections:
        console.print(Panel(
            ch1.sections[0].prose,
            title=f"[bold]Section 1: {ch1.sections[0].heading}[/bold]",
            border_style="green"
        ))

    if ch1.labs:
        console.print(Panel(
            f"[bold]{ch1.labs[0].title}[/bold]\n\n{ch1.labs[0].body}\n\n[dim]Goal: {ch1.labs[0].goal}[/dim]",
            title="Lab 1",
            border_style="yellow"
        ))

    console.print("\n[bold green]Content generation test complete.[/bold green]\n")