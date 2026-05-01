import requests
import json

OLLAMA_URL = "http://localhost:11434/api/generate"
MODEL      = "qwen3:8b"


def stream_ask(prompt: str, label: str, think: bool):
    print(f"\n{'='*60}")
    print(f"MODE: {label}  (think={think})")
    print(f"{'='*60}")

    payload = {
        "model":   MODEL,
        "prompt":  prompt,
        "stream":  True,
        "think":   think,          # ← official Ollama API parameter
        "options": {
            "temperature": 0.3,
            "num_ctx":     4096
        }
    }

    response = requests.post(OLLAMA_URL, json=payload, stream=True, timeout=None)

    in_thinking = False
    had_thinking = False

    for line in response.iter_lines():
        if not line:
            continue
        data = json.loads(line)

        # Ollama streams thinking in a separate "thinking" field
        thinking_token = data.get("thinking", "")
        answer_token   = data.get("response", "")

        if thinking_token:
            if not in_thinking:
                print("\n[THINKING BLOCK STARTED]", flush=True)
                in_thinking  = True
                had_thinking = True
            print(f"💭 {thinking_token}", end="", flush=True)

        if answer_token:
            if in_thinking:
                print("\n[THINKING BLOCK ENDED]", flush=True)
                in_thinking = False
            print(answer_token, end="", flush=True)

        if data.get("done"):
            break

    print(f"\n\n→ Thinking happened: {had_thinking}")
    print(f"→ Done.")


# ── Test 1: Thinking ON ───────────────────────────────────────────────────────
stream_ask(
    prompt = "What is 2+2? Answer in one word.",
    label  = "THINKING ON",
    think  = True
)

# ── Test 2: Thinking OFF ──────────────────────────────────────────────────────
stream_ask(
    prompt = "What is 2+2? Answer in one word.",
    label  = "THINKING OFF",
    think  = False
)