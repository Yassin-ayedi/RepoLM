import os
import json
import re
from pathlib import Path

from rich.console import Console

from content_gen import ChapterContent
from story_planner import BookPlan

console = Console()

OUTPUT_DIR = "output"


# ── Code line tokenizer (minimal syntax highlighting) ────────────────────────

def _tokenize_line(line: str, language: str) -> str:
    """Convert a raw code line into HTML with syntax highlighting spans."""

    if language == "python":
        keywords = r'\b(import|from|as|def|class|return|if|else|elif|for|while|with|in|not|and|or|True|False|None|try|except|raise|pass|break|continue|async|await|yield|lambda|global|nonlocal|is)\b'
        line = re.sub(r'(#.*)$', r'<span class="cm">\1</span>', line)
        if '<span class="cm">' not in line:
            line = re.sub(keywords, r'<span class="kw">\1</span>', line)
            line = re.sub(r'(["\'])(?:(?=(\\?))\2.)*?\1', r'<span class="str">\g<0></span>', line)
            line = re.sub(r'\b(\d+\.?\d*)\b', r'<span class="num">\1</span>', line)
            line = re.sub(r'\b([A-Z][a-zA-Z0-9_]*)\b', r'<span class="cls">\1</span>', line)
            line = re.sub(r'\b([a-z_][a-zA-Z0-9_]*)\s*(?=\()', r'<span class="fn">\1</span>', line)
    else:
        line = re.sub(r'(//.*|#.*)$', r'<span class="cm">\1</span>', line)

    return line


def _build_code_panel_data(files_content: dict[str, str], chapter_content: ChapterContent) -> str:
    """
    Build the JavaScript PANELS object for a chapter.
    Maps filename → array of {code, tip} objects.
    """
    # Build tooltip map from code_refs: (file, line) → tooltip
    tooltip_map: dict[tuple[str, int], str] = {}
    for section in chapter_content.sections:
        for ref in section.code_refs:
            for ln in range(ref.line_start, ref.line_end + 1):
                tooltip_map[(ref.file, ln)] = ref.tooltip

    panels_js = "const PANELS = {\n"

    for filepath, code in files_content.items():
        lang     = _detect_language(filepath)
        lines    = code.split("\n")
        key      = filepath.replace("/", "_").replace(".", "_").replace("-", "_")

        panels_js += f'  "{filepath}": {{\n'
        panels_js += f'    file: "{filepath}",\n'
        panels_js += f'    language: "{lang}",\n'
        panels_js += '    lines: [\n'

        for i, raw_line in enumerate(lines, start=1):
            escaped  = raw_line.replace("\\", "\\\\").replace("`", "\\`").replace("${", "\\${")
            html     = _tokenize_line(escaped, lang)
            tip      = tooltip_map.get((filepath, i), "")
            tip_safe = tip.replace('"', '\\"').replace("\n", " ")
            panels_js += f'      {{ code: `{html}`, tip: "{tip_safe}" }},\n'

        panels_js += '    ]\n'
        panels_js += '  },\n'

    panels_js += "};"
    return panels_js


def _detect_language(filepath: str) -> str:
    ext_map = {
        ".py": "python", ".js": "javascript", ".ts": "typescript",
        ".jsx": "javascript", ".tsx": "typescript", ".go": "go",
        ".rs": "rust", ".java": "java", ".cpp": "cpp", ".c": "c",
    }
    ext = Path(filepath).suffix.lower()
    return ext_map.get(ext, "text")


# ── Prose renderer — embeds .ref spans and concept popups ────────────────────

def _render_prose(prose: str, code_refs: list, concept_refs: list) -> str:
    """
    Take the LLM prose and wrap code references and concept terms
    in the interactive spans the frontend uses.
    """
    import re as _re
    html = prose

    # Wrap code references first (they are more specific — function names with parens)
    for ref in code_refs:
        label = _re.escape(ref.label)
        file  = ref.file.replace("'", "\\'")
        ls    = ref.line_start
        le    = ref.line_end
        replacement = (
            f'<span class="ref" onclick="openPanel(\'{ref.file}\'); highlight({ls},{le})">'
            f'{ref.label}'
            f'</span>'
        )
        # Replace ALL occurrences so every mention is clickable
        html = _re.sub(_re.escape(ref.label), replacement, html)

    # Wrap concept terms (only first occurrence — avoid wrapping already-wrapped spans)
    for cr in concept_refs:
        term       = cr.term
        # Skip if already wrapped (term is inside a span)
        if f'ref concept">{term}' in html:
            continue
        popup_html = cr.popup.replace('"', '&quot;')
        replacement = (
            f'<span class="concept-tooltip-wrap">'
            f'<span class="ref concept">{term}</span>'
            f'<div class="concept-popup">'
            f'<div class="concept-popup-title">{term}</div>'
            f'<p>{popup_html}</p>'
            f'</div>'
            f'</span>'
        )
        html = html.replace(term, replacement, 1)

    return html


# ── Chapter HTML ─────────────────────────────────────────────────────────────

def _render_chapter_html(
    content:      ChapterContent,
    book:         BookPlan,
    all_contents: list[ChapterContent],
) -> str:
    total    = len(book.chapters)
    prev_ch  = next((c for c in book.chapters if c.number == content.chapter - 1), None)
    next_ch  = next((c for c in book.chapters if c.number == content.chapter + 1), None)

    # Progress dots
    dots_html = ""
    for i in range(1, total + 1):
        if i < content.chapter:
            cls = "done"
        elif i == content.chapter:
            cls = "active"
        else:
            cls = ""
        dots_html += f'<div class="ch-dot {cls}"></div>'

    # Sections
    sections_html = ""
    for section in content.sections:
        prose_html = _render_prose(section.prose, section.code_refs, section.concept_refs)
        sentences = prose_html.replace(". ", ".|").split("|")
        chunks, current = [], []
        for s in sentences:
            current.append(s)
            if len(current) >= 3:
                chunks.append(" ".join(current))
                current = []
        if current:
            chunks.append(" ".join(current))
        paras_html = "".join(f"<p>{c.strip()}</p>" for c in chunks if c.strip()) or f"<p>{prose_html}</p>"
        sections_html += f"""
        <div class="section">
          <div class="section-label">{section.heading}</div>
          <div class="prose">{paras_html}</div>
        </div>
        """

    # Data flow
    df         = content.data_flow
    receives   = df.get("receives", "—")
    produces   = df.get("produces", "—")
    prev_title = prev_ch.title if prev_ch else "—"
    next_title = next_ch.title if next_ch else "—"

    flow_html = f"""
    <div class="section">
      <div class="section-label">Data flow</div>
      <div class="flow-row">
        <div class="flow-node">
          <div class="flow-dir">← from ch.{content.chapter - 1}</div>
          <div class="flow-title">{prev_title}</div>
          <div class="flow-vals">{receives}</div>
        </div>
        <div class="flow-arrow-col">→</div>
        <div class="flow-node active-node">
          <div class="flow-dir">this chapter</div>
          <div class="flow-title">{content.title}</div>
          <div class="flow-vals">transformation happens here</div>
        </div>
        <div class="flow-arrow-col">→</div>
        <div class="flow-node">
          <div class="flow-dir">to ch.{content.chapter + 1} →</div>
          <div class="flow-title">{next_title}</div>
          <div class="flow-vals">{produces}</div>
        </div>
      </div>
    </div>
    """ if prev_ch and next_ch else ""

    # Labs
    labs_html = '<div class="section"><div class="section-label">Labs</div>'
    for lab in content.labs:
        body_escaped = lab.body.replace("`", "&#96;")
        labs_html += f"""
        <div class="lab" id="lab{lab.number}">
          <div class="lab-head" onclick="toggleLab('lab{lab.number}')">
            <span class="lab-num">0{lab.number}</span>
            <span class="lab-type">{lab.type}</span>
            <span class="lab-title">{lab.title}</span>
            <span class="lab-chevron">▼</span>
          </div>
          <div class="lab-body">
            <p>{body_escaped}</p>
            <div class="lab-goal">{lab.goal}</div>
          </div>
        </div>
        """
    labs_html += "</div>"

    # Summary
    summary_items = "".join(f"<li>{s}</li>" for s in content.summary)
    summary_html  = f"""
    <div class="section">
      <div class="section-label">Chapter summary</div>
      <ul class="summary-list">{summary_items}</ul>
    </div>
    """

    # Next chapter card
    next_html = ""
    if next_ch:
        next_content = next((c for c in all_contents if c.chapter == next_ch.number), None)
        next_title   = next_ch.title
        next_html = f"""
        <a class="next-chapter" href="chapter_{next_ch.number}.html">
          <div>
            <div class="next-label">Next chapter</div>
            <div class="next-title">{next_title}</div>
          </div>
          <div class="next-arrow">→</div>
        </a>
        """

    # File map
    file_rows = ""
    for f in book.chapters[content.chapter - 1].files:
        file_rows += f"""
        <div class="file-row" onclick="openPanel('{f}')">
          <div class="file-name-col">{f}</div>
          <div class="file-role-col">click to view code</div>
        </div>
        """

    panels_js    = _build_code_panel_data(content.files_content, content)
    panels_js_escaped = panels_js

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Ch.{content.chapter} — {content.title}</title>
<link href="https://fonts.googleapis.com/css2?family=Lora:ital,wght@0,400;0,500;1,400&family=JetBrains+Mono:wght@400;500&family=DM+Sans:wght@300;400;500&display=swap" rel="stylesheet">
<style>
  *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
  :root {{
    --bg: #0f0e0d; --surface: #161513; --surface2: #1d1b19;
    --border: rgba(255,255,255,0.07); --border2: rgba(255,255,255,0.12);
    --text: #e8e4dc; --text-muted: #8a8478; --text-dim: #4a4740;
    --accent: #c9a96e; --accent2: #7eb8a4; --accent3: #9b8fd4;
    --code-bg: #131211;
  }}
  html {{ scroll-behavior: smooth; }}
  body {{ background: var(--bg); color: var(--text); font-family: 'DM Sans', sans-serif; font-size: 16px; line-height: 1.8; }}
  .page {{ max-width: 780px; margin: 0 auto; padding: 80px 40px 120px; }}
  .chapter-eyebrow {{ display: flex; align-items: center; gap: 12px; margin-bottom: 32px; }}
  .ch-tag {{ font-family: 'JetBrains Mono', monospace; font-size: 11px; color: var(--accent); letter-spacing: 0.1em; text-transform: uppercase; border: 1px solid rgba(201,169,110,0.25); padding: 4px 10px; border-radius: 3px; }}
  .ch-progress {{ display: flex; gap: 4px; align-items: center; }}
  .ch-dot {{ width: 20px; height: 3px; border-radius: 2px; background: var(--text-dim); }}
  .ch-dot.done {{ background: var(--accent2); }}
  .ch-dot.active {{ background: var(--accent); }}
  .chapter-title {{ font-family: 'Lora', serif; font-size: 52px; font-weight: 400; line-height: 1.1; color: var(--text); margin-bottom: 16px; letter-spacing: -0.02em; }}
  .chapter-sub {{ font-size: 17px; color: var(--text-muted); font-weight: 300; margin-bottom: 56px; max-width: 560px; line-height: 1.6; }}
  .section-label {{ font-family: 'JetBrains Mono', monospace; font-size: 10px; letter-spacing: 0.12em; text-transform: uppercase; color: var(--text-dim); margin-bottom: 20px; display: flex; align-items: center; gap: 10px; }}
  .section-label::after {{ content: ''; flex: 1; height: 1px; background: var(--border); }}
  .section {{ margin-bottom: 64px; }}
  .prose p {{ font-size: 16.5px; line-height: 1.85; color: #ccc8c0; margin-bottom: 24px; font-weight: 300; }}
  .ref {{ position: relative; color: var(--accent); font-family: 'JetBrains Mono', monospace; font-size: 13.5px; background: rgba(201,169,110,0.08); border: 1px solid rgba(201,169,110,0.18); padding: 1px 7px; border-radius: 4px; cursor: pointer; transition: all 0.15s ease; display: inline-block; white-space: nowrap; }}
  .ref:hover {{ background: rgba(201,169,110,0.16); border-color: rgba(201,169,110,0.4); color: #e8c98a; }}
  .ref.concept {{ color: var(--accent2); background: rgba(126,184,164,0.08); border-color: rgba(126,184,164,0.2); }}
  .ref.concept:hover {{ background: rgba(126,184,164,0.16); border-color: var(--accent2); }}
  .concept-tooltip-wrap {{ position: relative; display: inline; }}
  .concept-popup {{ display: none; position: absolute; top: calc(100% + 10px); left: 50%; transform: translateX(-50%); width: 300px; background: #1a1917; border: 1px solid rgba(126,184,164,0.3); border-radius: 8px; padding: 14px; z-index: 300; pointer-events: none; box-shadow: 0 12px 40px rgba(0,0,0,0.5); }}
  .concept-tooltip-wrap:hover .concept-popup {{ display: block; }}
  .concept-popup-title {{ font-family: 'JetBrains Mono', monospace; font-size: 10px; color: var(--accent2); text-transform: uppercase; letter-spacing: 0.1em; margin-bottom: 8px; }}
  .concept-popup p {{ font-size: 12.5px; color: #a0a090; line-height: 1.65; margin: 0; font-weight: 300; }}
  .file-map {{ display: flex; flex-direction: column; gap: 2px; }}
  .file-row {{ display: flex; border-radius: 5px; overflow: hidden; border: 1px solid var(--border); cursor: pointer; transition: border-color 0.15s; }}
  .file-row:hover {{ border-color: var(--border2); }}
  .file-row.active {{ border-color: rgba(201,169,110,0.4); }}
  .file-name-col {{ font-family: 'JetBrains Mono', monospace; font-size: 12px; color: var(--accent); padding: 10px 14px; background: var(--surface2); min-width: 200px; display: flex; align-items: center; flex-shrink: 0; }}
  .file-role-col {{ font-size: 13px; color: var(--text-muted); padding: 10px 16px; background: var(--surface); display: flex; align-items: center; flex: 1; font-weight: 300; }}
  .flow-row {{ display: grid; grid-template-columns: 1fr 40px 1fr 40px 1fr; gap: 0; align-items: stretch; }}
  .flow-node {{ border: 1px solid var(--border); border-radius: 6px; padding: 16px 18px; background: var(--surface); }}
  .flow-node.active-node {{ border-color: rgba(201,169,110,0.4); background: rgba(201,169,110,0.04); }}
  .flow-arrow-col {{ display: flex; align-items: center; justify-content: center; color: var(--text-dim); font-size: 18px; }}
  .flow-dir {{ font-family: 'JetBrains Mono', monospace; font-size: 9px; color: var(--text-dim); text-transform: uppercase; letter-spacing: 0.08em; margin-bottom: 4px; }}
  .flow-title {{ font-size: 13px; font-weight: 500; color: var(--text); margin-bottom: 8px; }}
  .flow-vals {{ font-family: 'JetBrains Mono', monospace; font-size: 11px; color: var(--accent2); line-height: 1.8; }}
  .lab {{ border: 1px solid var(--border); border-radius: 8px; overflow: hidden; margin-bottom: 16px; }}
  .lab-head {{ display: flex; align-items: center; gap: 12px; padding: 14px 20px; background: var(--surface2); border-bottom: 1px solid var(--border); cursor: pointer; user-select: none; }}
  .lab-num {{ font-family: 'JetBrains Mono', monospace; font-size: 10px; color: var(--accent); border: 1px solid rgba(201,169,110,0.3); padding: 2px 8px; border-radius: 3px; }}
  .lab-type {{ font-family: 'JetBrains Mono', monospace; font-size: 10px; color: var(--text-dim); text-transform: uppercase; letter-spacing: 0.08em; }}
  .lab-title {{ font-size: 14px; font-weight: 400; color: var(--text); flex: 1; }}
  .lab-chevron {{ color: var(--text-dim); font-size: 12px; transition: transform 0.2s; }}
  .lab.open .lab-chevron {{ transform: rotate(180deg); }}
  .lab-body {{ display: none; padding: 20px 24px; background: var(--surface); }}
  .lab.open .lab-body {{ display: block; }}
  .lab-body p {{ font-size: 14.5px; color: #b8b0a4; line-height: 1.8; font-weight: 300; margin-bottom: 14px; }}
  .lab-goal {{ margin-top: 16px; padding: 10px 14px; background: rgba(126,184,164,0.06); border-left: 2px solid var(--accent2); border-radius: 0 4px 4px 0; font-size: 12.5px; color: var(--text-muted); font-style: italic; }}
  .summary-list {{ list-style: none; }}
  .summary-list li {{ display: flex; gap: 14px; padding: 12px 0; border-bottom: 1px solid var(--border); font-size: 14.5px; color: #b8b4ac; font-weight: 300; line-height: 1.65; }}
  .summary-list li:last-child {{ border-bottom: none; }}
  .summary-list li::before {{ content: '—'; color: var(--accent); flex-shrink: 0; font-family: 'JetBrains Mono', monospace; }}
  .next-chapter {{ margin-top: 80px; padding: 32px 36px; background: var(--surface); border: 1px solid var(--border); border-radius: 8px; display: flex; justify-content: space-between; align-items: center; cursor: pointer; transition: border-color 0.2s; text-decoration: none; }}
  .next-chapter:hover {{ border-color: var(--border2); }}
  .next-label {{ font-family: 'JetBrains Mono', monospace; font-size: 10px; color: var(--text-dim); text-transform: uppercase; letter-spacing: 0.1em; margin-bottom: 8px; }}
  .next-title {{ font-family: 'Lora', serif; font-size: 24px; color: var(--text); font-weight: 400; }}
  .next-arrow {{ font-size: 28px; color: var(--text-dim); }}
  .code-panel {{ position: fixed; top: 0; right: -540px; width: 520px; height: 100vh; background: var(--code-bg); border-left: 1px solid var(--border2); display: flex; flex-direction: column; transition: right 0.35s cubic-bezier(0.4,0,0.2,1); z-index: 100; overflow: hidden; box-shadow: -8px 0 32px rgba(0,0,0,0.4); }}
  .code-panel.open {{ right: 0; }}
  body.panel-open .page {{ padding-right: 540px; transition: padding-right 0.35s cubic-bezier(0.4,0,0.2,1); }}
  .panel-header {{ padding: 20px 24px 16px; border-bottom: 1px solid var(--border); flex-shrink: 0; }}
  .panel-file {{ font-family: 'JetBrains Mono', monospace; font-size: 12px; color: var(--accent2); margin-bottom: 4px; }}
  .panel-desc {{ font-size: 13px; color: var(--text-muted); font-weight: 300; }}
  .panel-close {{ position: absolute; top: 18px; right: 20px; width: 28px; height: 28px; border: 1px solid var(--border2); background: transparent; color: var(--text-muted); border-radius: 4px; cursor: pointer; font-size: 14px; display: flex; align-items: center; justify-content: center; transition: all 0.15s; }}
  .panel-close:hover {{ background: var(--surface2); color: var(--text); }}
  .panel-code {{ flex: 1; overflow-y: auto; padding: 20px 0; }}
  .code-line {{ display: flex; align-items: flex-start; padding: 0 24px; min-height: 26px; cursor: pointer; transition: background 0.1s; position: relative; }}
  .code-line:hover {{ background: rgba(255,255,255,0.03); }}
  .code-line.highlighted {{ background: rgba(201,169,110,0.07); }}
  .code-line.highlighted::before {{ content: ''; position: absolute; left: 0; top: 0; bottom: 0; width: 2px; background: var(--accent); }}
  .line-num {{ font-family: 'JetBrains Mono', monospace; font-size: 11px; color: var(--text-dim); min-width: 32px; padding-top: 3px; user-select: none; flex-shrink: 0; }}
  .line-code {{ font-family: 'JetBrains Mono', monospace; font-size: 12.5px; line-height: 22px; padding-top: 2px; white-space: pre; flex: 1; color: #d0d0c8; }}
  .line-tooltip {{ display: none; position: absolute; left: 60px; right: 8px; top: 100%; margin-top: 4px; background: #252320; border: 1px solid var(--border2); border-radius: 6px; padding: 12px 16px; font-family: 'DM Sans', sans-serif; font-size: 13px; color: #b8b4ac; line-height: 1.6; z-index: 200; white-space: normal; pointer-events: none; box-shadow: 0 8px 32px rgba(0,0,0,0.4); }}
  .code-line:hover .line-tooltip {{ display: block; }}
  .overlay {{ display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.4); z-index: 99; }}
  .overlay.show {{ display: block; }}
  .kw {{ color: #c792ea; }} .fn {{ color: #82aaff; }} .str {{ color: #c3e88d; }}
  .num {{ color: #f78c6c; }} .cls {{ color: #ffcb6b; }} .cm {{ color: #546e65; font-style: italic; }}
  .back-link {{ display: inline-flex; align-items: center; gap: 8px; font-family: 'JetBrains Mono', monospace; font-size: 11px; color: var(--text-dim); text-decoration: none; margin-bottom: 48px; letter-spacing: 0.06em; text-transform: uppercase; transition: color 0.15s; }}
  .back-link:hover {{ color: var(--text-muted); }}
</style>
</head>
<body>
<div class="overlay" id="overlay" onclick="closePanel()"></div>
<div class="code-panel" id="codePanel">
  <div class="panel-header">
    <div class="panel-file" id="panelFile"></div>
    <div class="panel-desc">Hover any line to see what it does</div>
    <button class="panel-close" onclick="closePanel()">✕</button>
  </div>
  <div class="panel-code" id="panelCode"></div>
</div>

<div class="page">
  <a class="back-link" href="index.html">← table of contents</a>

  <div class="chapter-eyebrow">
    <span class="ch-tag">Ch. {str(content.chapter).zfill(2)}</span>
    <div class="ch-progress">{dots_html}</div>
  </div>

  <h1 class="chapter-title">{content.title}</h1>
  <p class="chapter-sub">{content.concept[:160]}...</p>

  <div class="section">
    <div class="section-label">Why this chapter exists</div>
    <div class="prose">
      <p>{content.concept}</p>
      <p>{content.why_approach}</p>
    </div>
  </div>

  <div class="section">
    <div class="section-label">Files in this chapter</div>
    <div class="file-map">{file_rows}</div>
  </div>

  {sections_html}
  {flow_html}
  {labs_html}
  {summary_html}
  {next_html}
</div>

<script>
{panels_js_escaped}

let currentPanel = null;

function openPanel(filepath) {{
  const data = PANELS[filepath];
  if (!data) return;
  currentPanel = filepath;
  document.getElementById('panelFile').textContent = data.file;
  const container = document.getElementById('panelCode');
  container.innerHTML = '';
  data.lines.forEach((l, i) => {{
    const div = document.createElement('div');
    div.className = 'code-line';
    const num = document.createElement('div');
    num.className = 'line-num';
    num.textContent = l.code.trim() === '' ? '' : (i + 1);
    const code = document.createElement('div');
    code.className = 'line-code';
    code.innerHTML = l.code || ' ';
    div.appendChild(num);
    div.appendChild(code);
    if (l.tip) {{
      const tip = document.createElement('div');
      tip.className = 'line-tooltip';
      tip.innerHTML = l.tip;
      div.appendChild(tip);
    }}
    container.appendChild(div);
  }});
  document.getElementById('codePanel').classList.add('open');
  document.getElementById('overlay').classList.add('show');
  document.body.classList.add('panel-open');
  document.querySelectorAll('.file-row').forEach(r => r.classList.remove('active'));
  const rows = document.querySelectorAll('.file-row');
  rows.forEach(r => {{ if (r.querySelector('.file-name-col')?.textContent === filepath) r.classList.add('active'); }});
}}

function highlight(start, end) {{
  setTimeout(() => {{
    document.querySelectorAll('.code-line').forEach((l, i) => {{
      if (i + 1 >= start && i + 1 <= end) l.classList.add('highlighted');
    }});
  }}, 100);
}}

function closePanel() {{
  document.getElementById('codePanel').classList.remove('open');
  document.getElementById('overlay').classList.remove('show');
  document.body.classList.remove('panel-open');
  document.querySelectorAll('.file-row').forEach(r => r.classList.remove('active'));
  currentPanel = null;
}}

function toggleLab(id) {{
  document.getElementById(id).classList.toggle('open');
}}

document.addEventListener('keydown', e => {{ if (e.key === 'Escape') closePanel(); }});
</script>
</body>
</html>"""


# ── Index page ────────────────────────────────────────────────────────────────

def _render_index_html(book: BookPlan, all_contents: list[ChapterContent]) -> str:
    cards = ""
    for ch, content in zip(book.chapters, all_contents):
        concept_preview = content.concept[:120] + "..." if len(content.concept) > 120 else content.concept
        files_str = ", ".join(ch.files[:3]) + ("..." if len(ch.files) > 3 else "")
        cards += f"""
        <a class="chapter-card" href="chapter_{ch.number}.html">
          <div class="card-num">Ch. {str(ch.number).zfill(2)}</div>
          <div class="card-title">{ch.title}</div>
          <div class="card-preview">{concept_preview}</div>
          <div class="card-files">{files_str}</div>
        </a>
        """

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>{book.repo_name} — RepoTeach</title>
<link href="https://fonts.googleapis.com/css2?family=Lora:ital,wght@0,400;0,500;1,400&family=JetBrains+Mono:wght@400;500&family=DM+Sans:wght@300;400;500&display=swap" rel="stylesheet">
<style>
  *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
  :root {{ --bg: #0f0e0d; --surface: #161513; --surface2: #1d1b19; --border: rgba(255,255,255,0.07); --border2: rgba(255,255,255,0.12); --text: #e8e4dc; --text-muted: #8a8478; --text-dim: #4a4740; --accent: #c9a96e; --accent2: #7eb8a4; }}
  body {{ background: var(--bg); color: var(--text); font-family: 'DM Sans', sans-serif; min-height: 100vh; }}
  .page {{ max-width: 860px; margin: 0 auto; padding: 80px 40px 120px; }}
  .eyebrow {{ font-family: 'JetBrains Mono', monospace; font-size: 11px; color: var(--accent2); letter-spacing: 0.1em; text-transform: uppercase; margin-bottom: 24px; }}
  .book-title {{ font-family: 'Lora', serif; font-size: 56px; font-weight: 400; line-height: 1.1; margin-bottom: 16px; letter-spacing: -0.02em; }}
  .book-sub {{ font-size: 17px; color: var(--text-muted); font-weight: 300; margin-bottom: 72px; }}
  .chapters-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: 16px; }}
  .chapter-card {{ display: block; padding: 28px 32px; background: var(--surface); border: 1px solid var(--border); border-radius: 10px; text-decoration: none; transition: border-color 0.2s, background 0.2s; }}
  .chapter-card:hover {{ border-color: var(--border2); background: var(--surface2); }}
  .card-num {{ font-family: 'JetBrains Mono', monospace; font-size: 10px; color: var(--accent); letter-spacing: 0.1em; text-transform: uppercase; margin-bottom: 12px; }}
  .card-title {{ font-family: 'Lora', serif; font-size: 22px; color: var(--text); font-weight: 400; margin-bottom: 12px; line-height: 1.3; }}
  .card-preview {{ font-size: 13.5px; color: var(--text-muted); line-height: 1.65; margin-bottom: 16px; font-weight: 300; }}
  .card-files {{ font-family: 'JetBrains Mono', monospace; font-size: 11px; color: var(--text-dim); }}
</style>
</head>
<body>
<div class="page">
  <div class="eyebrow">RepoTeach</div>
  <h1 class="book-title">{book.repo_name}</h1>
  <p class="book-sub">An educational breakdown of the codebase — {len(book.chapters)} chapters, generated by AI.</p>
  <div class="chapters-grid">{cards}</div>
</div>
</body>
</html>"""


# ── Main renderer ─────────────────────────────────────────────────────────────

def render_book(book: BookPlan, all_contents: list[ChapterContent], output_dir: str = OUTPUT_DIR):
    """
    Render all chapters + index to HTML files.
    """
    os.makedirs(output_dir, exist_ok=True)
    console.print(f"\n[bold]Rendering book to {output_dir}/[/bold]\n")

    for content in all_contents:
        html     = _render_chapter_html(content, book, all_contents)
        filename = f"chapter_{content.chapter}.html"
        filepath = os.path.join(output_dir, filename)
        Path(filepath).write_text(html, encoding="utf-8")
        console.print(f"[green]✓[/green] {filename}")

    index_html = _render_index_html(book, all_contents)
    Path(os.path.join(output_dir, "index.html")).write_text(index_html, encoding="utf-8")
    console.print(f"[green]✓[/green] index.html")
    console.print(f"\n[bold green]Book rendered → {output_dir}/index.html[/bold green]\n")