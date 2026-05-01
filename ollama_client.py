import requests
import json


OLLAMA_URL = "http://localhost:11434/api/generate"
MODEL      = "qwen3:8b"


def ask(prompt: str, think: bool = False, debug: bool = False) -> str:
    """
    Send a prompt to Qwen3 and return the response text.

    think=True  → turns on Qwen3 thinking mode (slower, better reasoning)
                  use this for story planning
    think=False → direct response (faster, more fluent)
                  use this for content generation
    """

    # Qwen3 thinking mode is controlled by a special tag in the prompt
    if think:
        full_prompt = f"/think\n{prompt}"
    else:
        full_prompt = f"/no_think\n{prompt}"

    payload = {
        "model":  MODEL,
        "prompt": full_prompt,
        "stream": False,
        "options": {
            "temperature": 0.3,   # low = more focused, less random
            "num_ctx":     8192,  # context window size
        }
    }

    if debug:
        print(f"\n[ollama_client] sending prompt ({len(full_prompt)} chars)...")

    try:
        response = requests.post(OLLAMA_URL, json=payload, timeout=None )
        response.raise_for_status()
    except requests.exceptions.ConnectionError:
        raise ConnectionError(
            "Cannot reach Ollama. Make sure 'ollama serve' is running."
        )
    except requests.exceptions.Timeout:
        raise TimeoutError(
            "Qwen3 took too long to respond. Try a shorter prompt or restart Ollama."
        )

    data = response.json()
    raw  = data.get("response", "")

    # Qwen3 wraps its thinking inside <think>...</think> tags.
    # We strip that out — we only want the final answer.
    if "<think>" in raw and "</think>" in raw:
        after_think = raw.split("</think>")[-1].strip()
        return after_think

    return raw.strip()


def ask_for_json(prompt: str, think: bool = False, debug: bool = False) -> dict | list:
    """
    Same as ask() but expects JSON back and parses it.
    Strips markdown code fences if the model wraps output in ```json ... ```
    """
    raw = ask(prompt, think=think, debug=debug)

    # Strip markdown fences if present
    clean = raw.strip()
    if clean.startswith("```"):
        lines = clean.split("\n")
        # remove first line (```json or ```) and last line (```)
        lines = lines[1:] if lines[0].startswith("```") else lines
        lines = lines[:-1] if lines[-1].strip() == "```" else lines
        clean = "\n".join(lines).strip()

    try:
        return json.loads(clean)
    except json.JSONDecodeError as e:
        raise ValueError(
            f"Qwen3 did not return valid JSON.\n"
            f"Error: {e}\n"
            f"Raw response:\n{raw[:500]}"
        )


# ── Quick test ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    from rich.console import Console
    from rich.panel import Panel

    console = Console()

    console.print("\n[bold cyan]Testing Ollama connection...[/bold cyan]\n")

    # Test 1: basic response
    console.print("[dim]Test 1 — basic prompt[/dim]")
    result = ask("In one sentence, what is a heatmap in computer vision?")
    console.print(Panel(result, title="Qwen3 response", border_style="green"))

    # Test 2: JSON response
    console.print("\n[dim]Test 2 — JSON output[/dim]")
    result_json = ask_for_json(
        "Return a JSON object with two keys: 'status' with value 'ok' "
        "and 'model' with value 'qwen3'. Return JSON only, no explanation."
    )
    console.print(Panel(str(result_json), title="Parsed JSON", border_style="green"))

    # Test 3: thinking mode
    console.print("\n[dim]Test 3 — thinking mode (slower)[/dim]")
    result_think = ask(
        "A project has these files: main.py, model.py, utils.py, train.py. "
        "Which file should be explained first to a new developer and why? "
        "Answer in one sentence.",
        think=True
    )
    console.print(Panel(result_think, title="Qwen3 (thinking mode)", border_style="yellow"))

    console.print("\n[bold green]All tests passed. Ollama is ready.[/bold green]\n")