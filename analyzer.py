import re
import ast
from dataclasses import dataclass, field
from pathlib import Path

from rich.console import Console
from rich.tree import Tree
from rich.table import Table

from ingestion import ingest, RepoManifest, FileEntry

console = Console()


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class FunctionInfo:
    name:       str
    signature:  str        # full def line
    start_line: int
    end_line:   int
    docstring:  str = ""   # first string literal inside the function if any


@dataclass
class FileAnalysis:
    path:         str
    language:     str
    imports:      list[str]        = field(default_factory=list)  # what this file imports
    imported_by:  list[str]        = field(default_factory=list)  # who imports this file
    functions:    list[FunctionInfo] = field(default_factory=list)
    classes:      list[str]        = field(default_factory=list)  # class names
    is_entry:     bool             = False  # True if this is an entry point
    entry_reason: str              = ""     # why we think it's an entry point


@dataclass
class ProjectGraph:
    files:        dict[str, FileAnalysis]  = field(default_factory=dict)
    entry_points: list[str]               = field(default_factory=list)
    language:     str                     = "unknown"  # dominant language

    def get_dependencies(self, path: str) -> list[str]:
        """Return files that this file imports (direct dependencies)."""
        return self.files[path].imports if path in self.files else []

    def get_dependents(self, path: str) -> list[str]:
        """Return files that import this file (reverse dependencies)."""
        return self.files[path].imported_by if path in self.files else []

    def to_llm_summary(self) -> str:
        """
        Produce a compact text summary of the project structure.
        This is what gets sent to the LLM story planner — not raw code,
        just the skeleton: files, their functions, and their connections.
        Keeps the prompt small and focused.
        """
        lines = []
        lines.append(f"PROJECT LANGUAGE: {self.language}")
        lines.append(f"TOTAL FILES: {len(self.files)}")
        lines.append("")

        lines.append("ENTRY POINTS:")
        if self.entry_points:
            for ep in self.entry_points:
                reason = self.files[ep].entry_reason
                lines.append(f"  - {ep}  ({reason})")
        else:
            lines.append("  (none detected — likely a library)")
        lines.append("")

        lines.append("FILE DEPENDENCY GRAPH:")
        for path, analysis in self.files.items():
            if analysis.imports:
                lines.append(f"  {path}")
                for imp in analysis.imports:
                    lines.append(f"    → imports: {imp}")
        lines.append("")

        lines.append("FUNCTIONS AND CLASSES PER FILE:")
        for path, analysis in self.files.items():
            items = []
            if analysis.classes:
                items += [f"class {c}" for c in analysis.classes]
            if analysis.functions:
                items += [f.name + "()" for f in analysis.functions]
            if items:
                lines.append(f"  {path}:")
                for item in items:
                    lines.append(f"    - {item}")
        lines.append("")

        return "\n".join(lines)


# ── Python analysis ───────────────────────────────────────────────────────────

def _analyze_python(file: FileEntry, all_paths: list[str]) -> FileAnalysis:
    """
    Use Python's AST to extract imports, functions, and classes.
    AST = Abstract Syntax Tree — Python can parse its own source code
    into a tree structure we can walk programmatically.
    """
    analysis = FileAnalysis(path=file.path, language="python")

    try:
        tree = ast.parse(file.content)
    except SyntaxError:
        # File has syntax errors — skip AST, do regex fallback below
        return _analyze_regex(file, all_paths)

    file_dir = str(Path(file.path).parent)

    for node in ast.walk(tree):

        # ── Imports ──────────────────────────────────────────────────────────
        if isinstance(node, ast.Import):
            for alias in node.names:
                resolved = _resolve_import(alias.name, file_dir, all_paths)
                if resolved:
                    analysis.imports.append(resolved)

        elif isinstance(node, ast.ImportFrom):
            if node.module:
                resolved = _resolve_import(node.module, file_dir, all_paths)
                if resolved:
                    analysis.imports.append(resolved)

        # ── Classes ──────────────────────────────────────────────────────────
        elif isinstance(node, ast.ClassDef):
            analysis.classes.append(node.name)

        # ── Functions ────────────────────────────────────────────────────────
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # Build readable signature
            args = []
            for arg in node.args.args:
                args.append(arg.arg)
            sig = f"def {node.name}({', '.join(args)})"

            # Grab docstring if present
            docstring = ""
            if (node.body and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)):
                docstring = node.body[0].value.value.strip()[:200]

            analysis.functions.append(FunctionInfo(
                name       = node.name,
                signature  = sig,
                start_line = node.lineno,
                end_line   = node.end_lineno or node.lineno,
                docstring  = docstring,
            ))

    # Remove duplicate imports
    analysis.imports = list(dict.fromkeys(analysis.imports))
    return analysis


def _resolve_import(module_name: str, file_dir: str, all_paths: list[str]) -> str | None:
    """
    Try to resolve a module name to an actual file in the repo.
    e.g. "from pose_estimator import X"  →  "pose_estimator.py"
    e.g. "from utils.preprocess import X" → "utils/preprocess.py"
    Returns None if it's an external library (torch, numpy, etc.)
    """
    # Convert module name to path candidates
    candidates = [
        module_name.replace(".", "/") + ".py",
        file_dir + "/" + module_name.replace(".", "/") + ".py",
        module_name.replace(".", "/") + "/__init__.py",
    ]

    # Normalize
    candidates = [c.lstrip("/").replace("\\", "/") for c in candidates]

    for candidate in candidates:
        if candidate in all_paths:
            return candidate

    # Not found in repo — it's an external library, skip it
    return None


# ── Regex fallback for non-Python or files with syntax errors ────────────────

def _analyze_regex(file: FileEntry, all_paths: list[str]) -> FileAnalysis:
    """
    Lightweight regex-based analysis for JS/TS/other languages.
    Less precise than AST but works across all languages.
    """
    analysis = FileAnalysis(path=file.path, language=file.language)
    content  = file.content

    # Imports — various patterns
    import_patterns = [
        r'^\s*import\s+["\']([^"\']+)["\']',           # JS: import 'x'
        r'^\s*(?:import|from)\s+([\w./]+)',              # Python/JS: import x / from x
        r'^\s*require\s*\(\s*["\']([^"\']+)["\']\s*\)', # JS: require('x')
        r'^\s*#include\s*[<"]([^>"]+)[>"]',             # C/C++: #include <x>
    ]

    file_dir = str(Path(file.path).parent)

    for pattern in import_patterns:
        for match in re.finditer(pattern, content, re.MULTILINE):
            module = match.group(1).strip()
            resolved = _resolve_import(module, file_dir, all_paths)
            if resolved and resolved not in analysis.imports:
                analysis.imports.append(resolved)

    # Functions
    func_patterns = [
        r'^\s*def\s+(\w+)\s*\(',                        # Python
        r'^\s*(?:async\s+)?function\s+(\w+)\s*\(',      # JS
        r'^\s*(?:public|private|protected)?\s*\w+\s+(\w+)\s*\(', # Java/C#
        r'^\s*func\s+(\w+)\s*\(',                       # Go
        r'^\s*fn\s+(\w+)\s*\(',                         # Rust
    ]

    for pattern in func_patterns:
        for match in re.finditer(pattern, content, re.MULTILINE):
            name = match.group(1)
            if name not in ("if", "for", "while", "switch", "catch"):
                lineno = content[:match.start()].count("\n") + 1
                analysis.functions.append(FunctionInfo(
                    name       = name,
                    signature  = match.group(0).strip(),
                    start_line = lineno,
                    end_line   = lineno,
                ))

    # Classes
    class_patterns = [
        r'^\s*class\s+(\w+)',                           # Python/JS/Java
        r'^\s*type\s+(\w+)\s+struct',                   # Go
        r'^\s*struct\s+(\w+)',                          # C/Rust
    ]

    for pattern in class_patterns:
        for match in re.finditer(pattern, content, re.MULTILINE):
            analysis.classes.append(match.group(1))

    return analysis


# ── Entry point detection ─────────────────────────────────────────────────────

def _detect_entry_points(analyses: dict[str, FileAnalysis], manifest: RepoManifest):
    """
    Mark files as entry points based on multiple signals.
    An entry point is where the program starts — main.py, app.py, server.py, etc.
    """
    for path, analysis in analyses.items():
        filename = Path(path).name.lower()
        content  = manifest.get_file(path)
        text     = content.content if content else ""

        # Signal 1: well-known entry point filenames
        entry_names = {
            "main.py", "app.py", "server.py", "run.py", "train.py",
            "index.js", "index.ts", "server.js", "app.js",
            "main.go", "main.rs", "main.c", "main.cpp",
        }
        if filename in entry_names:
            analysis.is_entry     = True
            analysis.entry_reason = f"well-known entry point filename ({filename})"
            continue

        # Signal 2: Python if __name__ == "__main__" block
        if 'if __name__ == "__main__"' in text or "if __name__ == '__main__'" in text:
            analysis.is_entry     = True
            analysis.entry_reason = 'contains if __name__ == "__main__" block'
            continue

        # Signal 3: nobody imports this file (it's a root, not a module)
        if not analysis.imported_by and analysis.imports:
            analysis.is_entry     = True
            analysis.entry_reason = "not imported by any other file (root node)"


# ── Main analyzer ─────────────────────────────────────────────────────────────

def analyze(manifest: RepoManifest) -> ProjectGraph:
    """
    Full analysis pipeline: manifest → ProjectGraph.
    This is the only function the rest of the project calls.
    """
    console.print(f"\n[bold]Analyzing[/bold] {manifest.repo_name}...\n")

    all_paths = [f.path for f in manifest.files]
    analyses: dict[str, FileAnalysis] = {}

    # Detect dominant language
    lang_counts: dict[str, int] = {}
    for f in manifest.files:
        lang_counts[f.language] = lang_counts.get(f.language, 0) + 1
    dominant_lang = max(lang_counts, key=lang_counts.get) if lang_counts else "unknown"

    # Analyze each file
    for file in manifest.files:
        if file.language == "python":
            analysis = _analyze_python(file, all_paths)
        else:
            analysis = _analyze_regex(file, all_paths)
        analyses[file.path] = analysis

    # Build reverse dependency map (imported_by)
    for path, analysis in analyses.items():
        for dep in analysis.imports:
            if dep in analyses:
                if path not in analyses[dep].imported_by:
                    analyses[dep].imported_by.append(path)

    # Detect entry points
    _detect_entry_points(analyses, manifest)

    graph = ProjectGraph(
        files        = analyses,
        entry_points = [p for p, a in analyses.items() if a.is_entry],
        language     = dominant_lang,
    )

    console.print(f"[green]✓[/green] Analyzed [bold]{len(analyses)}[/bold] files")
    console.print(f"[green]✓[/green] Found [bold]{len(graph.entry_points)}[/bold] entry point(s): "
                  f"[cyan]{', '.join(graph.entry_points) or 'none'}[/cyan]")

    return graph


# ── Quick test ────────────────────────────────────────────────────────────────

if __name__ == "__main__":

    TEST_URL = "https://github.com/karpathy/micrograd"

    manifest = ingest(TEST_URL)
    graph    = analyze(manifest)

    # ── Dependency tree ───────────────────────────────────────────────────────
    console.print("\n[bold cyan]Dependency graph:[/bold cyan]")
    tree = Tree("[bold]repo[/bold]")

    for path, analysis in graph.files.items():
        label = f"[cyan]{path}[/cyan]"
        if analysis.is_entry:
            label += f" [yellow](entry: {analysis.entry_reason})[/yellow]"
        node = tree.add(label)
        for imp in analysis.imports:
            node.add(f"[dim]→ {imp}[/dim]")

    console.print(tree)

    # ── Functions table ───────────────────────────────────────────────────────
    console.print("\n[bold cyan]Functions found:[/bold cyan]")
    table = Table(border_style="cyan", show_lines=False)
    table.add_column("File",     style="cyan")
    table.add_column("Function", style="white")
    table.add_column("Line",     style="dim", justify="right")

    for path, analysis in graph.files.items():
        for fn in analysis.functions:
            table.add_row(path, fn.name + "()", str(fn.start_line))

    console.print(table)

    # ── LLM summary preview ───────────────────────────────────────────────────
    console.print("\n[bold cyan]LLM summary (what the story planner will receive):[/bold cyan]")
    console.print(graph.to_llm_summary())

    console.print("[bold green]Analysis complete.[/bold green]\n")