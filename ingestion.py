import os
import shutil
from pathlib import Path
from dataclasses import dataclass, field

import git
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table

console = Console()

# ── File types we care about ─────────────────────────────────────────────────

LANGUAGE_MAP = {
    ".py":    "python",
    ".js":    "javascript",
    ".ts":    "typescript",
    ".jsx":   "javascript",
    ".tsx":   "typescript",
    ".java":  "java",
    ".go":    "go",
    ".rs":    "rust",
    ".cpp":   "cpp",
    ".c":     "c",
    ".h":     "c",
    ".cs":    "csharp",
    ".rb":    "ruby",
    ".php":   "php",
    ".swift": "swift",
    ".kt":    "kotlin",
    ".r":     "r",
    ".sh":    "bash",
    ".yaml":  "yaml",
    ".yml":   "yaml",
    ".toml":  "toml",
    ".json":  "json",
    ".md":    "markdown",
    ".sql":   "sql",
}

# ── Folders and files to always skip ─────────────────────────────────────────

SKIP_DIRS = {
    ".git", ".github", "__pycache__", "node_modules", ".venv", "venv",
    "env", ".env", "dist", "build", ".next", ".nuxt", "coverage",
    ".pytest_cache", ".mypy_cache", "eggs", ".eggs", "htmlcov",
    "site-packages", ".tox", "target", "vendor", "third_party",
}

SKIP_FILES = {
    ".gitignore", ".gitattributes", ".dockerignore", "package-lock.json",
    "yarn.lock", "poetry.lock", "Pipfile.lock", "Cargo.lock",
    ".DS_Store", "Thumbs.db", ".env", ".env.local",
}

SKIP_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico",
    ".mp4", ".mp3", ".wav", ".pdf", ".zip", ".tar", ".gz",
    ".exe", ".dll", ".so", ".dylib", ".bin", ".whl", ".pyc",
    ".pyd", ".db", ".sqlite", ".h5", ".pt", ".pth", ".ckpt",
    ".safetensors", ".pkl", ".npy", ".npz",
}

# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class FileEntry:
    path: str           # relative path from repo root  e.g. "core/model.py"
    language: str       # e.g. "python"
    lines: int          # line count
    size: int           # bytes
    content: str        # full file content


@dataclass
class RepoManifest:
    repo_url:   str
    repo_name:  str
    local_path: str
    files:      list[FileEntry] = field(default_factory=list)

    # convenience
    def by_language(self) -> dict[str, list[FileEntry]]:
        result: dict[str, list[FileEntry]] = {}
        for f in self.files:
            result.setdefault(f.language, []).append(f)
        return result

    def get_file(self, path: str) -> FileEntry | None:
        for f in self.files:
            if f.path == path:
                return f
        return None

    def summary(self) -> dict:
        langs = self.by_language()
        return {
            "total_files": len(self.files),
            "total_lines": sum(f.lines for f in self.files),
            "languages":   {lang: len(files) for lang, files in langs.items()},
        }


# ── Core functions ────────────────────────────────────────────────────────────

def clone_repo(url: str, target_dir: str = "tmp_repos") -> str:
    """
    Clone a GitHub repo to a local folder.
    Returns the local path where it was cloned.
    If it already exists locally, skip cloning.
    """
    repo_name = url.rstrip("/").split("/")[-1].replace(".git", "")
    local_path = os.path.join(target_dir, repo_name)

    if os.path.exists(local_path):
        console.print(f"[dim]Repo already cloned at {local_path}, skipping.[/dim]")
        return local_path

    os.makedirs(target_dir, exist_ok=True)

    with Progress(
        SpinnerColumn(),
        TextColumn("[cyan]Cloning {task.description}..."),
        transient=True,
    ) as progress:
        progress.add_task(repo_name)
        git.Repo.clone_from(url, local_path, depth=1)  # depth=1 = faster, no full history

    console.print(f"[green]✓[/green] Cloned [bold]{repo_name}[/bold] → {local_path}")
    return local_path


def _should_skip(path: Path, rel_path: str) -> bool:
    """Return True if this file should be excluded from the manifest."""

    # Skip hidden files and folders
    for part in path.parts:
        if part.startswith(".") and part not in (".", ".."):
            return True

    # Skip blacklisted directories anywhere in the path
    for part in rel_path.split(os.sep):
        if part in SKIP_DIRS:
            return True

    # Skip blacklisted filenames
    if path.name in SKIP_FILES:
        return True

    # Skip by extension
    if path.suffix.lower() in SKIP_EXTENSIONS:
        return True

    # Skip files with no recognised extension (binaries, etc.)
    if path.suffix.lower() not in LANGUAGE_MAP:
        return True

    return False


def _read_file_safe(filepath: Path) -> str | None:
    """Read a file, returning None if it can't be decoded as text."""
    try:
        return filepath.read_text(encoding="utf-8", errors="strict")
    except (UnicodeDecodeError, PermissionError):
        try:
            return filepath.read_text(encoding="latin-1")
        except Exception:
            return None


def build_manifest(repo_url: str, local_path: str, max_file_lines: int = 1000) -> RepoManifest:
    """
    Walk the cloned repo and build a FileEntry list.
    Skips binary files, dependencies, and files over max_file_lines.
    """
    repo_name = os.path.basename(local_path)
    manifest  = RepoManifest(repo_url=repo_url, repo_name=repo_name, local_path=local_path)

    root = Path(local_path)
    all_paths = sorted(root.rglob("*"))

    skipped = 0
    too_large = 0

    for filepath in all_paths:
        if not filepath.is_file():
            continue

        rel_path = str(filepath.relative_to(root))

        if _should_skip(filepath, rel_path):
            skipped += 1
            continue

        content = _read_file_safe(filepath)
        if content is None:
            skipped += 1
            continue

        lines = content.count("\n") + 1

        # Skip very large files — likely generated or data files
        if lines > max_file_lines:
            too_large += 1
            continue

        language = LANGUAGE_MAP.get(filepath.suffix.lower(), "unknown")
        size     = filepath.stat().st_size

        manifest.files.append(FileEntry(
            path     = rel_path.replace("\\", "/"),  # normalize to forward slashes
            language = language,
            lines    = lines,
            size     = size,
            content  = content,
        ))

    console.print(
        f"[green]✓[/green] Found [bold]{len(manifest.files)}[/bold] files "
        f"[dim]({skipped} skipped, {too_large} too large)[/dim]"
    )
    return manifest


def ingest(url: str) -> RepoManifest:
    """
    Full ingestion pipeline: clone → walk → manifest.
    This is the only function the rest of the project calls.
    """
    console.print(f"\n[bold]Ingesting[/bold] {url}\n")
    local_path = clone_repo(url)
    manifest   = build_manifest(url, local_path)
    return manifest


def delete_repo(local_path: str):
    """Clean up the cloned repo from disk."""
    if os.path.exists(local_path):
        shutil.rmtree(local_path)
        console.print(f"[dim]Deleted {local_path}[/dim]")


# ── Quick test ────────────────────────────────────────────────────────────────

if __name__ == "__main__":

    # Use a small, well-known public repo for testing
    TEST_URL = "https://github.com/karpathy/micrograd"

    manifest = ingest(TEST_URL)
    summary  = manifest.summary()

    # Print summary table
    table = Table(title=f"Manifest — {manifest.repo_name}", border_style="cyan")
    table.add_column("Language",   style="cyan",  no_wrap=True)
    table.add_column("Files",      style="white", justify="right")

    for lang, count in sorted(summary["languages"].items(), key=lambda x: -x[1]):
        table.add_row(lang, str(count))

    console.print(table)
    console.print(f"\n[bold]Total:[/bold] {summary['total_files']} files, "
                  f"{summary['total_lines']:,} lines\n")

    # Print first 3 file paths so we can see what was found
    console.print("[dim]First 3 files:[/dim]")
    for f in manifest.files[:3]:
        console.print(f"  [cyan]{f.path}[/cyan]  ({f.lines} lines, {f.language})")

    console.print("\n[bold green]Ingestion complete.[/bold green]\n")