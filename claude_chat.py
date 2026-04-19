#!/usr/bin/env python3
"""
claude_chat.py — Comprehensive CLI for Claude Opus 4.7

Usage:
  python claude_chat.py          # Start interactive REPL
  python claude_chat.py --send   # One-shot send and exit

Commands (inside REPL):
  send / s     — Read prompt.txt and send to Claude
  status       — Show current settings
  effort       — Configure thinking effort level
  tools        — Enable/disable tools
  attach       — Toggle image/pdf/file attachments
  skills       — Enable/disable local skills
  history      — Show conversation summary
  clear        — Clear conversation history
  edit         — Open prompt.txt in $EDITOR
  help / h     — Show all commands
  exit / quit  — Quit
"""

import os
import sys
import json
import time
import base64
import argparse
from pathlib import Path
from datetime import datetime
from typing import Optional

# ─────────────────────────────────────────────────────────────
# CONFIGURATION  ← edit these or set environment variables
# ─────────────────────────────────────────────────────────────
API_KEY  = "Your API key here"
BASE_URL = "https://www.packyapi.com"

MODEL      = "claude-opus-4-7"
MAX_TOKENS = 128000          # maximum for claude-opus-4-7

# ── Proxy compatibility ────────────────────────────────────────
# Set both to False when using a third-party proxy that doesn't
# yet support the newer Anthropic API parameters.
USE_THINKING = True   # thinking: {type: "adaptive"}
USE_EFFORT   = True   # output_config: {effort: "..."}

# Pricing per million tokens (Opus 4.7, April 2026)
PRICE_INPUT_PER_M        = 5.00
PRICE_OUTPUT_PER_M       = 25.00
PRICE_CACHE_READ_PER_M   = 0.50    # 0.10 × input
PRICE_CACHE_WRITE_PER_M  = 6.25    # 1.25 × input

# ─────────────────────────────────────────────────────────────
# PATHS
# ─────────────────────────────────────────────────────────────
PROMPT_FILE   = "prompt.txt"
IMAGES_DIR    = "prompt_images"
PDFS_DIR      = "prompt_pdfs"
FILES_DIR     = "prompt_files"
OUTPUTS_DIR   = "outputs"
SKILLS_DIR    = "skills"
HISTORY_FILE  = ".conversation_history.json"

# ─────────────────────────────────────────────────────────────
# TOOLS
# ─────────────────────────────────────────────────────────────
TOOL_DEFS = {
    "web_search": {
        "definition": {"type": "web_search_20260209", "name": "web_search"},
        "description": "Search the web for up-to-date information",
    },
    "web_fetch": {
        "definition": {"type": "web_fetch_20260209", "name": "web_fetch"},
        "description": "Fetch and read the content of a specific URL",
    },
    "code_execution": {
        "definition": {"type": "code_execution_20260120", "name": "code_execution"},
        "description": "Execute Python in a secure server-side sandbox",
    },
}

# ─────────────────────────────────────────────────────────────
# EFFORT LEVELS  (Opus 4.7 supports xhigh)
# ─────────────────────────────────────────────────────────────
EFFORT_LEVELS = {
    "1": ("low",    "Fast, minimal reasoning"),
    "2": ("medium", "Balanced"),
    "3": ("high",   "Deep thinking (API default)"),
    "4": ("xhigh",  "Extended thinking — best for most tasks (Claude Code default)"),
    "5": ("max",    "Maximum effort — prioritises correctness over cost"),
}

# ─────────────────────────────────────────────────────────────
# DEFAULT SKILL FILES (written to skills/ if none exist)
# ─────────────────────────────────────────────────────────────
DEFAULT_SKILLS = {
    "coding": """\
# Coding Expert

You are an expert software engineer.
- Write clean, production-ready, well-named code
- Explain key design decisions concisely
- Handle edge cases and errors
- Follow the language's conventions and idioms
""",
    "research": """\
# Research Assistant

You excel at thorough, balanced research.
- Cite sources and distinguish fact from speculation
- Synthesise findings into clear, actionable insights
- Acknowledge uncertainty where it exists
""",
    "writing": """\
# Writing Assistant

You are a skilled writer and editor.
- Adapt style and tone to the audience
- Ensure clarity, conciseness, and good flow
- Preserve the author's voice while improving quality
""",
}

# ─────────────────────────────────────────────────────────────
# SESSION STATE
# ─────────────────────────────────────────────────────────────
class Session:
    def __init__(self):
        self.effort: str           = "xhigh"
        self.enabled_tools: set    = set()
        self.use_images: bool      = False
        self.use_pdfs: bool        = False
        self.use_files: bool       = False
        self.enabled_skills: set   = set()
        self.messages: list        = []   # full conversation history (in-memory)
        self.turn_count: int       = 0
        self.total_input_tokens: int  = 0
        self.total_output_tokens: int = 0
        self.total_cost: float     = 0.0

# ─────────────────────────────────────────────────────────────
# CLIENT
# ─────────────────────────────────────────────────────────────
def make_client() -> "anthropic.Anthropic":
    import anthropic
    return anthropic.Anthropic(api_key=API_KEY, base_url=BASE_URL)

# ─────────────────────────────────────────────────────────────
# HISTORY  (strip binary for persistence)
# ─────────────────────────────────────────────────────────────

# Only the fields each block type actually needs in the API request.
# model_dump() on newer SDK objects includes internal fields like
# `parsed_output: null` that strict proxy schemas reject.
_BLOCK_FIELDS: dict = {
    "text":                              {"type", "text"},
    "thinking":                          {"type", "thinking", "signature"},
    "tool_use":                          {"type", "id", "name", "input"},
    "tool_result":                       {"type", "tool_use_id", "content", "is_error"},
    "server_tool_use":                   {"type", "id", "name", "input"},
    "bash_code_execution_tool_result":   {"type", "content"},
    "image":                             {"type", "source"},
    "document":                          {"type", "source", "title", "citations"},
}

def _clean_block(block: dict) -> dict:
    """Keep only API-required fields; drop SDK-internal nulls like parsed_output."""
    t = block.get("type", "")
    allowed = _BLOCK_FIELDS.get(t)
    if allowed:
        return {k: v for k, v in block.items() if k in allowed}
    # Unknown type: at least strip None values
    return {k: v for k, v in block.items() if v is not None}


def _clean_content(content):
    """Convert SDK objects → clean dicts, strip binary blobs for persistence."""
    if isinstance(content, str):
        return content
    cleaned = []
    for block in content:
        if hasattr(block, "model_dump"):
            block = block.model_dump()
        if not isinstance(block, dict):
            cleaned.append({"type": "text", "text": str(block)})
            continue
        t = block.get("type", "")
        if t == "image":
            cleaned.append({"type": "text", "text": "[image attachment — not persisted]"})
        elif t == "document":
            cleaned.append({"type": "text", "text": f"[pdf: {block.get('title','document')} — not persisted]"})
        else:
            cleaned.append(_clean_block(block))
    return cleaned


def save_history(messages: list):
    serialisable = []
    for msg in messages:
        serialisable.append({
            "role": msg["role"],
            "content": _clean_content(msg["content"]),
        })
    with open(HISTORY_FILE, "w") as f:
        json.dump(serialisable, f, indent=2, default=str)


def load_history() -> list:
    p = Path(HISTORY_FILE)
    if not p.exists():
        return []
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return []

# ─────────────────────────────────────────────────────────────
# SKILLS
# ─────────────────────────────────────────────────────────────
def ensure_default_skills():
    sp = Path(SKILLS_DIR)
    sp.mkdir(exist_ok=True)
    if not any(sp.glob("*.md")):
        for name, content in DEFAULT_SKILLS.items():
            (sp / f"{name}.md").write_text(content)
        print(f"  ✨ Created example skills in {SKILLS_DIR}/")


def load_skills() -> dict:
    skills = {}
    for f in sorted(Path(SKILLS_DIR).glob("*.md")):
        try:
            skills[f.stem] = f.read_text()
        except IOError:
            pass
    return skills


def build_system(session: Session, skills: dict) -> str:
    base = (
        "You are Claude, an AI assistant made by Anthropic. "
        "Be helpful, accurate, and thoughtful."
    )
    if not session.enabled_skills:
        return base
    parts = [base]
    for name in sorted(session.enabled_skills):
        if name in skills:
            parts.append(f"\n---\n## Skill: {name}\n\n{skills[name]}")
    return "\n".join(parts)

# ─────────────────────────────────────────────────────────────
# PROMPT & ATTACHMENTS
# ─────────────────────────────────────────────────────────────
def read_prompt() -> str:
    p = Path(PROMPT_FILE)
    if not p.exists():
        return ""
    return p.read_text(encoding="utf-8").strip()


def collect_images() -> list:
    blocks = []
    exts = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp"}
    d = Path(IMAGES_DIR)
    if not d.exists():
        return blocks
    for f in sorted(d.iterdir()):
        mime = exts.get(f.suffix.lower())
        if not mime:
            continue
        data = base64.standard_b64encode(f.read_bytes()).decode()
        blocks.append({
            "type": "image",
            "source": {"type": "base64", "media_type": mime, "data": data},
        })
        print(f"    + image: {f.name}")
    return blocks


def collect_pdfs() -> list:
    blocks = []
    d = Path(PDFS_DIR)
    if not d.exists():
        return blocks
    for f in sorted(d.glob("*.pdf")):
        data = base64.standard_b64encode(f.read_bytes()).decode()
        blocks.append({
            "type": "document",
            "source": {"type": "base64", "media_type": "application/pdf", "data": data},
            "title": f.stem,
        })
        print(f"    + pdf:   {f.name}")
    return blocks


def collect_files() -> list:
    blocks = []
    text_exts = {
        ".txt", ".md", ".py", ".js", ".ts", ".jsx", ".tsx",
        ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
        ".html", ".css", ".xml", ".csv", ".sql", ".sh",
        ".c", ".cpp", ".h", ".java", ".go", ".rs", ".rb",
        ".r", ".m", ".swift", ".kt",
    }
    d = Path(FILES_DIR)
    if not d.exists():
        return blocks
    for f in sorted(d.iterdir()):
        if f.suffix.lower() not in text_exts:
            continue
        try:
            content = f.read_text(encoding="utf-8", errors="replace")
            lang = f.suffix.lstrip(".")
            blocks.append({
                "type": "text",
                "text": f"```{lang} title=\"{f.name}\"\n{content}\n```",
            })
            print(f"    + file:  {f.name}")
        except IOError:
            pass
    return blocks

# ─────────────────────────────────────────────────────────────
# COST & METADATA
# ─────────────────────────────────────────────────────────────
def compute_cost(usage) -> tuple:
    inp   = getattr(usage, "input_tokens", 0)
    out   = getattr(usage, "output_tokens", 0)
    cr    = getattr(usage, "cache_read_input_tokens", 0)
    cw    = getattr(usage, "cache_creation_input_tokens", 0)
    c_inp = inp / 1e6 * PRICE_INPUT_PER_M
    c_out = out / 1e6 * PRICE_OUTPUT_PER_M
    c_cr  = cr  / 1e6 * PRICE_CACHE_READ_PER_M
    c_cw  = cw  / 1e6 * PRICE_CACHE_WRITE_PER_M
    return c_inp, c_out, c_cr, c_cw


def extract_tools_used(content_blocks) -> list:
    names = []
    for b in content_blocks:
        t = getattr(b, "type", "") if not isinstance(b, dict) else b.get("type", "")
        if t in ("tool_use", "server_tool_use"):
            name = getattr(b, "name", None) or (b.get("name") if isinstance(b, dict) else None)
            if name:
                names.append(name)
    return names


def extract_text(content_blocks) -> str:
    parts = []
    for b in content_blocks:
        t = getattr(b, "type", "") if not isinstance(b, dict) else b.get("type", "")
        if t == "text":
            txt = getattr(b, "text", None) or (b.get("text") if isinstance(b, dict) else None)
            if txt:
                parts.append(txt)
        elif t == "thinking":
            thinking = getattr(b, "thinking", None) or (b.get("thinking") if isinstance(b, dict) else None)
            if thinking:
                parts.append(f"<thinking>\n{thinking}\n</thinking>")
    return "\n".join(parts)

# ─────────────────────────────────────────────────────────────
# SAVE RESPONSE TO MARKDOWN
# ─────────────────────────────────────────────────────────────
def save_markdown(
    prompt: str,
    response_text: str,
    usage,
    tools_used: list,
    elapsed: float,
    session: Session,
) -> str:
    Path(OUTPUTS_DIR).mkdir(exist_ok=True)
    ts   = datetime.now()
    name = f"response_{ts.strftime('%Y%m%d_%H%M%S')}_turn{session.turn_count}.md"
    path = Path(OUTPUTS_DIR) / name

    inp  = getattr(usage, "input_tokens", 0)
    out  = getattr(usage, "output_tokens", 0)
    cr   = getattr(usage, "cache_read_input_tokens", 0)
    cw   = getattr(usage, "cache_creation_input_tokens", 0)
    c_inp, c_out, c_cr, c_cw = compute_cost(usage)
    total_cost = c_inp + c_out + c_cr + c_cw
    spd  = out / elapsed if elapsed > 0 else 0

    md = f"""\
---
model: {MODEL}
date: {ts.isoformat()}
turn: {session.turn_count}
effort: {session.effort}
tools_enabled: {sorted(session.enabled_tools)}
tools_called: {tools_used}
skills_enabled: {sorted(session.enabled_skills)}
---

# Turn {session.turn_count} — {ts.strftime("%Y-%m-%d %H:%M:%S")}

**Model:** `{MODEL}` | **Effort:** `{session.effort}` | **Turn:** {session.turn_count}

---

## Prompt

{prompt}

---
<br><br><br><br><br><br><br><br>
## Response

{response_text}

---
<br><br><br><br><br><br><br><br><br><br><br><br><br><br>
## Metadata

### Token Usage

| Metric | Tokens |
|--------|-------:|
| Input tokens | {inp:,} |
| Output tokens | {out:,} |
| Cache read tokens | {cr:,} |
| Cache write tokens | {cw:,} |
| **Total** | **{inp + out + cr + cw:,}** |

### Performance

| Metric | Value |
|--------|-------|
| Response time | {elapsed:.2f} s |
| Output token speed | {spd:.1f} tok/s |

### Cost Breakdown

| Component | Tokens | Rate | Cost |
|-----------|-------:|------|-----:|
| Input | {inp:,} | ${PRICE_INPUT_PER_M:.2f}/M | ${c_inp:.6f} |
| Output | {out:,} | ${PRICE_OUTPUT_PER_M:.2f}/M | ${c_out:.6f} |
| Cache read | {cr:,} | ${PRICE_CACHE_READ_PER_M:.2f}/M | ${c_cr:.6f} |
| Cache write | {cw:,} | ${PRICE_CACHE_WRITE_PER_M:.2f}/M | ${c_cw:.6f} |
| **Total** | | | **${total_cost:.6f}** |

### Tools Called

{", ".join(tools_used) if tools_used else "_(none)_"}

### Session Cumulative

| Metric | Value |
|--------|------:|
| Turns completed | {session.turn_count} |
| Total input tokens | {session.total_input_tokens:,} |
| Total output tokens | {session.total_output_tokens:,} |
| Session total cost | ${session.total_cost:.6f} |
"""
    path.write_text(md)
    return str(path)

# ─────────────────────────────────────────────────────────────
# SEND MESSAGE
# ─────────────────────────────────────────────────────────────
def send_message(client, session: Session, skills: dict) -> Optional[str]:
    import anthropic

    prompt_text = read_prompt()
    if not prompt_text:
        print("  ⚠️  prompt.txt is empty. Write your question there first.")
        return None

    print(f"\n  📤 Prompt loaded ({len(prompt_text):,} chars)")

    # ── Build user content blocks ──────────────────────────────
    blocks = []
    if session.use_images:
        img_blocks = collect_images()
        blocks.extend(img_blocks)
    if session.use_pdfs:
        pdf_blocks = collect_pdfs()
        blocks.extend(pdf_blocks)
    if session.use_files:
        file_blocks = collect_files()
        blocks.extend(file_blocks)
    blocks.append({"type": "text", "text": prompt_text})

    user_msg = {
        "role": "user",
        "content": blocks if len(blocks) > 1 else prompt_text,
    }
    session.messages.append(user_msg)

    # ── Build API params ───────────────────────────────────────
    tools = [TOOL_DEFS[t]["definition"] for t in session.enabled_tools]
    params = dict(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        **({"thinking": {"type": "adaptive"}} if USE_THINKING else {}),
        **({"output_config": {"effort": session.effort}} if USE_EFFORT else {}),
        system=build_system(session, skills),
        messages=session.messages,
    )
    if tools:
        params["tools"] = tools

    # ── Stream (with pause_turn continuation) ─────────────────
    print(f"  ⏳ Streaming response…\n")
    print("─" * 60)

    all_text     = ""
    all_content  = []
    tools_used   = []
    final_usage  = None
    start_time   = time.time()
    current_msgs = session.messages

    while True:
        try:
            with client.messages.stream(
                **{**params, "messages": current_msgs}
            ) as stream:
                for event in stream:
                    if event.type == "content_block_delta":
                        if event.delta.type == "text_delta":
                            print(event.delta.text, end="", flush=True)
                            all_text += event.delta.text
                        elif event.delta.type == "thinking_delta":
                            # Uncomment the next line to show thinking:
                            # print(f"\n[thinking] {event.delta.thinking}", flush=True)
                            pass
                response = stream.get_final_message()

        except anthropic.BadRequestError as e:
            print(f"\n  ❌ Bad request: {e.message}")
            session.messages.pop()   # remove the user msg we appended
            return None
        except anthropic.AuthenticationError:
            print("\n  ❌ Authentication error — check API_KEY")
            session.messages.pop()
            return None
        except anthropic.RateLimitError as e:
            wait = int(e.response.headers.get("retry-after", "60"))
            print(f"\n  ❌ Rate limited — retry after {wait}s")
            session.messages.pop()
            return None
        except anthropic.APIConnectionError:
            print("\n  ❌ Network error — check internet connection")
            session.messages.pop()
            return None
        except anthropic.APIStatusError as e:
            print(f"\n  ❌ API error ({e.status_code}): {e.message}")
            session.messages.pop()
            return None

        all_content.extend(response.content)
        tools_used.extend(extract_tools_used(response.content))
        final_usage = response.usage

        if response.stop_reason != "pause_turn":
            break

        # Server-side tool loop hit its limit — continue
        partial_dicts = _clean_content(response.content)
        current_msgs = current_msgs + [{"role": "assistant", "content": partial_dicts}]

    elapsed = time.time() - start_time
    print("\n" + "─" * 60)

    # ── Update session stats ───────────────────────────────────
    inp = getattr(final_usage, "input_tokens", 0)
    out = getattr(final_usage, "output_tokens", 0)
    session.total_input_tokens  += inp
    session.total_output_tokens += out
    session.turn_count          += 1
    c_inp, c_out, c_cr, c_cw    = compute_cost(final_usage)
    turn_cost                    = c_inp + c_out + c_cr + c_cw
    session.total_cost          += turn_cost
    spd                          = out / elapsed if elapsed > 0 else 0

    cr = getattr(final_usage, "cache_read_input_tokens", 0)
    cw = getattr(final_usage, "cache_creation_input_tokens", 0)

    print(f"\n  📊 tokens: {inp:,} in / {out:,} out", end="")
    if cr or cw:
        print(f" | cache: {cr:,} read / {cw:,} written", end="")
    print(f"\n  ⚡ speed:  {spd:.1f} tok/s  ({elapsed:.2f}s)")
    print(f"  💰 cost:   ${turn_cost:.6f}  (session: ${session.total_cost:.6f})")
    if tools_used:
        print(f"  🔧 tools:  {', '.join(tools_used)}")

    # ── Append assistant response to history ──────────────────
    assistant_content = _clean_content(all_content)
    session.messages.append({"role": "assistant", "content": assistant_content})
    save_history(session.messages)

    # ── Save markdown ──────────────────────────────────────────
    full_text = extract_text(all_content)
    out_file  = save_markdown(
        prompt_text, full_text, final_usage, tools_used, elapsed, session
    )
    print(f"  💾 saved:  {out_file}")

    return full_text

# ─────────────────────────────────────────────────────────────
# INTERACTIVE UI HELPERS
# ─────────────────────────────────────────────────────────────
def show_status(session: Session):
    tools_str  = ", ".join(sorted(session.enabled_tools)) or "none"
    skills_str = ", ".join(sorted(session.enabled_skills)) or "none"
    print(f"""
╔══════════════════════════════════════════════════╗
║  MODEL      {MODEL:<36}║
║  MAX TOKENS {MAX_TOKENS:<36,}║
║  EFFORT     {session.effort:<36}║
║  TOOLS      {tools_str:<36}║
║  IMAGES     {"✅  (" + IMAGES_DIR + "/)" if session.use_images else "❌":<36}║
║  PDFS       {"✅  (" + PDFS_DIR + "/)" if session.use_pdfs else "❌":<36}║
║  FILES      {"✅  (" + FILES_DIR + "/)" if session.use_files else "❌":<36}║
║  SKILLS     {skills_str:<36}║
║  TURNS      {str(session.turn_count):<36}║
║  SESSION $  ${session.total_cost:<35.6f}║
╚══════════════════════════════════════════════════╝""")


def show_help():
    print("""
╔══════════════════════════════════════════════════════════╗
║                    CLAUDE CHAT HELP                     ║
╠══════════════════════════════════════════════════════════╣
║  send / s      Read prompt.txt and send to Claude       ║
║  status        Show current settings                    ║
║  effort        Choose thinking effort (low→max)         ║
║  tools         Enable/disable web search, code exec…    ║
║  attach        Toggle image/PDF/file attachment dirs    ║
║  skills        Enable/disable local skill files         ║
║  history       Summarise conversation turns             ║
║  clear         Wipe conversation history                ║
║  edit          Open prompt.txt in $EDITOR               ║
║  help / h      Show this screen                         ║
║  exit / quit   Quit                                     ║
╠══════════════════════════════════════════════════════════╣
║  WORKFLOW                                               ║
║  1. Write your question in prompt.txt                   ║
║  2. Type  send  (or just press Enter)                   ║
║  3. Response streams to terminal & saves to outputs/    ║
║  4. For follow-ups: update prompt.txt, type send again  ║
╠══════════════════════════════════════════════════════════╣
║  ATTACHMENTS                                            ║
║  prompt_images/  JPEG/PNG/GIF/WebP images              ║
║  prompt_pdfs/    PDF documents                          ║
║  prompt_files/   Text/code files (content injected)     ║
╠══════════════════════════════════════════════════════════╣
║  SKILLS                                                 ║
║  Add .md files to  skills/  to define custom skills.    ║
║  Enabled skills are appended to the system prompt.      ║
╚══════════════════════════════════════════════════════════╝""")


def configure_effort(session: Session):
    print("\n  🧠 EFFORT LEVELS:")
    for k, (level, desc) in EFFORT_LEVELS.items():
        mark = "→" if level == session.effort else " "
        print(f"    {mark} {k}. {level:<8} {desc}")
    choice = input("\n  Select [1-5, Enter=keep]: ").strip()
    if choice in EFFORT_LEVELS:
        session.effort = EFFORT_LEVELS[choice][0]
        print(f"  ✅ Effort → {session.effort}")


def configure_tools(session: Session):
    tool_list = list(TOOL_DEFS.keys())
    while True:
        print("\n  🔧 TOOLS:")
        for i, (name, info) in enumerate(TOOL_DEFS.items(), 1):
            st = "✅" if name in session.enabled_tools else "❌"
            print(f"    {i}. {st} {name:<16} {info['description']}")
        print("    a. Enable all   n. Disable all   b. Back")
        choice = input("\n  Toggle [1-3 / a / n / b]: ").strip().lower()
        if choice == "b":
            break
        elif choice == "a":
            session.enabled_tools = set(tool_list)
            print("  ✅ All tools enabled")
        elif choice == "n":
            session.enabled_tools = set()
            print("  ✅ All tools disabled")
        elif choice.isdigit() and 1 <= int(choice) <= len(tool_list):
            name = tool_list[int(choice) - 1]
            if name in session.enabled_tools:
                session.enabled_tools.discard(name)
                print(f"  ❌ {name} disabled")
            else:
                session.enabled_tools.add(name)
                print(f"  ✅ {name} enabled")


def configure_attachments(session: Session):
    while True:
        print("\n  📎 ATTACHMENTS:")
        print(f"    1. {'✅' if session.use_images else '❌'} Images   ({IMAGES_DIR}/)")
        print(f"    2. {'✅' if session.use_pdfs   else '❌'} PDFs     ({PDFS_DIR}/)")
        print(f"    3. {'✅' if session.use_files  else '❌'} Files    ({FILES_DIR}/)")
        print("    b. Back")
        choice = input("\n  Toggle [1-3 / b]: ").strip().lower()
        if choice == "b":
            break
        elif choice == "1":
            session.use_images = not session.use_images
            if session.use_images:
                Path(IMAGES_DIR).mkdir(exist_ok=True)
            print(f"  {'✅' if session.use_images else '❌'} Images {'on' if session.use_images else 'off'}")
        elif choice == "2":
            session.use_pdfs = not session.use_pdfs
            if session.use_pdfs:
                Path(PDFS_DIR).mkdir(exist_ok=True)
            print(f"  {'✅' if session.use_pdfs else '❌'} PDFs {'on' if session.use_pdfs else 'off'}")
        elif choice == "3":
            session.use_files = not session.use_files
            if session.use_files:
                Path(FILES_DIR).mkdir(exist_ok=True)
            print(f"  {'✅' if session.use_files else '❌'} Files {'on' if session.use_files else 'off'}")


def configure_skills(session: Session, skills: dict):
    if not skills:
        print(f"\n  📚 No skill files found in {SKILLS_DIR}/")
        print(f"     Create .md files there to add custom skills.")
        return
    skill_list = list(skills.keys())
    while True:
        print("\n  📚 SKILLS:")
        for i, name in enumerate(skill_list, 1):
            st = "✅" if name in session.enabled_skills else "❌"
            first = skills[name].split("\n")[0].lstrip("# ").strip()[:50]
            print(f"    {i}. {st} {name:<16} {first}")
        print("    a. Enable all   n. Disable all   b. Back")
        choice = input(f"\n  Toggle [1-{len(skill_list)} / a / n / b]: ").strip().lower()
        if choice == "b":
            break
        elif choice == "a":
            session.enabled_skills = set(skill_list)
            print("  ✅ All skills enabled")
        elif choice == "n":
            session.enabled_skills = set()
            print("  ✅ All skills disabled")
        elif choice.isdigit() and 1 <= int(choice) <= len(skill_list):
            name = skill_list[int(choice) - 1]
            if name in session.enabled_skills:
                session.enabled_skills.discard(name)
                print(f"  ❌ {name} disabled")
            else:
                session.enabled_skills.add(name)
                print(f"  ✅ {name} enabled")


def show_history(session: Session):
    if not session.messages:
        print("\n  📭 No conversation history yet.")
        return
    print(f"\n  📜 HISTORY  ({len(session.messages)} messages):")
    for i, msg in enumerate(session.messages, 1):
        role = msg["role"].upper()
        content = msg["content"]
        if isinstance(content, str):
            preview = content[:80].replace("\n", " ")
        elif isinstance(content, list):
            preview = ""
            for b in content:
                t = b.get("type") if isinstance(b, dict) else getattr(b, "type", "")
                if t == "text":
                    txt = b.get("text") if isinstance(b, dict) else getattr(b, "text", "")
                    preview = (txt or "")[:80].replace("\n", " ")
                    break
            if not preview:
                preview = f"[{len(content)} blocks]"
        else:
            preview = str(content)[:80]
        print(f"    {i:>2}. [{role:<9}] {preview}…")

# ─────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Claude Chat CLI")
    parser.add_argument("--send", action="store_true",
                        help="Send prompt.txt immediately and exit (non-interactive)")
    args = parser.parse_args()

    # ── Bootstrap directories & files ─────────────────────────
    for d in [OUTPUTS_DIR]:
        Path(d).mkdir(exist_ok=True)
    ensure_default_skills()
    if not Path(PROMPT_FILE).exists():
        Path(PROMPT_FILE).write_text("", encoding="utf-8")

    # ── Import anthropic (give a helpful message if missing) ──
    try:
        import anthropic  # noqa: F401
    except ImportError:
        print("ERROR: anthropic package not found.")
        print("Install it with:  pip install anthropic  or  uv add anthropic")
        sys.exit(1)

    # ── Session setup ──────────────────────────────────────────
    session = Session()
    session.messages = load_history()
    skills  = load_skills()

    try:
        client = make_client()
    except Exception as e:
        print(f"ERROR: Could not create Anthropic client: {e}")
        sys.exit(1)

    # ── One-shot mode ──────────────────────────────────────────
    if args.send:
        send_message(client, session, skills)
        return

    # ── Interactive REPL ───────────────────────────────────────
    print("""
╔══════════════════════════════════════════════════════════╗
║          CLAUDE CHAT  ·  claude-opus-4-7                ║
║     Type  help  for commands  ·  Ctrl-C or exit  quit   ║
╚══════════════════════════════════════════════════════════╝""")

    if session.messages:
        turns = sum(1 for m in session.messages if m["role"] == "user")
        print(f"\n  📂 Resumed conversation ({turns} previous turns)")
    else:
        print(f"\n  ✨ New conversation  —  write your prompt in {PROMPT_FILE}")

    print(f"  📚 Skills available: {', '.join(skills.keys()) if skills else 'none'}")
    show_status(session)

    while True:
        try:
            cmd = input("\n> ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\n\n  👋 Goodbye!")
            break

        cmd_lower = cmd.lower()

        if cmd_lower in ("exit", "quit", "q"):
            print("\n  👋 Goodbye!")
            break

        elif cmd_lower in ("send", "s", ""):
            if cmd_lower == "" and not read_prompt():
                print(f"  💡 Write your question in {PROMPT_FILE} then type  send")
            else:
                send_message(client, session, skills)

        elif cmd_lower in ("help", "h"):
            show_help()

        elif cmd_lower == "status":
            show_status(session)

        elif cmd_lower == "effort":
            configure_effort(session)

        elif cmd_lower == "tools":
            configure_tools(session)

        elif cmd_lower in ("attach", "attachments"):
            configure_attachments(session)

        elif cmd_lower == "skills":
            configure_skills(session, skills)

        elif cmd_lower == "history":
            show_history(session)

        elif cmd_lower == "clear":
            confirm = input("  ⚠️  Clear ALL conversation history? [y/N]: ").strip().lower()
            if confirm == "y":
                session.messages = []
                session.turn_count = 0
                session.total_cost = session.total_input_tokens = session.total_output_tokens = 0
                if Path(HISTORY_FILE).exists():
                    Path(HISTORY_FILE).unlink()
                print("  ✅ History cleared")

        elif cmd_lower == "edit":
            editor = os.environ.get("EDITOR", "open" if sys.platform == "darwin" else "nano")
            os.system(f'{editor} "{PROMPT_FILE}"')

        elif cmd_lower == "reload":
            skills = load_skills()
            print(f"  ✅ Reloaded {len(skills)} skill(s): {', '.join(skills.keys()) or 'none'}")

        else:
            print(f"  ❓ Unknown command '{cmd}'.  Type  help  for the list.")


if __name__ == "__main__":
    main()
