<p align="center">
  <h1 align="center">Claude Chat</h1>
  <p align="center">A powerful terminal-based chat client for Claude Opus 4.7</p>
  <p align="center">
    <img src="https://img.shields.io/badge/python-3.12+-blue.svg" alt="Python 3.12+" />
    <img src="https://img.shields.io/badge/license-MIT-green.svg" alt="License: MIT" />
    <img src="https://img.shields.io/badge/model-claude--opus--4--7-orange.svg" alt="Model: Claude Opus 4.7" />
    <a href="https://github.com/topics/claude"><img src="https://img.shields.io/badge/topic-claude-lightgrey.svg" alt="Topic: claude" /></a>
  </p>
</p>

---

A feature-rich CLI chat interface for **Claude Opus 4.7** built on the Anthropic Messages API. Write prompts in `prompt.txt`, hit Enter, and get streamed responses with full cost tracking, tool execution, and local skill support.

<p align="center">
  <strong><a href="#features">Features</a></strong>
  ·
  <strong><a href="#quick-start">Quick Start</a></strong>
  ·
  <strong><a href="#usage">Usage</a></strong>
  ·
  <strong><a href="#configuration">Configuration</a></strong>
  ·
  <strong><a href="#commands">Commands</a></strong>
  ·
  <strong><a href="#project-structure">Structure</a></strong>
</p>

---

## Features

| Capability | Details |
|---|---|
| **Streaming responses** | Real-time token-by-token output in the terminal |
| **Built-in tools** | `web_search`, `web_fetch`, `code_execution` |
| **Extended thinking** | Configurable effort levels from `low` to `max` |
| **Multi-modal input** | Attach images, PDFs, and code files |
| **Local skills** | Custom `.md` skill files injected into the system prompt |
| **Conversation history** | Persisted to JSON; resume across sessions |
| **Cost tracking** | Per-turn and cumulative cost with cache-aware pricing |
| **Markdown exports** | Every response saved with full metadata to `outputs/` |
| **Proxy compatible** | Configurable `BASE_URL` for third-party API proxies |
| **One-shot mode** | `--send` flag for scripting and automation |

## Quick Start

```bash
# Install dependencies
pip install anthropic
# or
uv sync

# Set your API key (or edit claude_chat.py directly)
export ANTHROPIC_API_KEY="your-key-here"

# Start the interactive REPL
python claude_chat.py

# Or send a one-shot prompt and exit
echo "What is 42 * 1337?" > prompt.txt
python claude_chat.py --send
```

## Usage

### Interactive Mode

```
> send          # Reads prompt.txt and streams a response
> tools         # Enable web_search, code_execution, etc.
> effort        # Set thinking depth (low → max)
> attach        # Toggle image/PDF/file attachments
> skills        # Activate custom skill files
> status        # View current configuration & session stats
> history       # Review conversation turns
> clear         # Wipe conversation history
> exit          # Quit
```

### One-Shot Mode

```bash
python claude_chat.py --send
```

Useful for scripts, cron jobs, or CI pipelines.

### Multi-Modal Attachments

Enable attachments via the `attach` command, then drop files into the corresponding directories:

```
prompt_images/   JPEG, PNG, GIF, WebP — base64-encoded and sent
prompt_pdfs/     PDF documents — embedded in the API request
prompt_files/    Text & code files — content injected as markdown
```

### Local Skills

Create `.md` files in `skills/` to define domain-specific behaviors. Enabled skills are appended to the system prompt:

```markdown
# skills/coding.md
You are an expert software engineer...
```

Example skill files (`coding.md`, `research.md`, `writing.md`) are auto-created on first run.

## Configuration

Edit the constants at the top of `claude_chat.py` or set environment variables:

```python
API_KEY     = "your-api-key"        # Anthropic API key
BASE_URL    = "https://api.anthropic.com"  # Or a third-party proxy
MODEL       = "claude-opus-4-7"    # Model identifier
MAX_TOKENS  = 128000               # Maximum output tokens

USE_THINKING = True   # Enable extended thinking
USE_EFFORT   = True   # Enable effort level control
```

### Proxy Support

For proxies that don't support newer Anthropic API parameters:

```python
USE_THINKING = False   # Disable thinking block
USE_EFFORT   = False   # Disable output_config
```

### Pricing

Cost tracking uses current Opus 4.7 pricing (April 2026):

| Component | Rate |
|---|---|
| Input tokens | $5.00 / 1M |
| Output tokens | $25.00 / 1M |
| Cache read | $0.50 / 1M |
| Cache write | $6.25 / 1M |

Update these constants if pricing changes.

## Commands

| Command | Description |
|---|---|
| `send` / `s` | Read `prompt.txt` and send to Claude |
| `status` | Show current settings and session stats |
| `effort` | Configure thinking effort level |
| `tools` | Enable/disable built-in tools |
| `attach` | Toggle image/PDF/file attachment directories |
| `skills` | Enable/disable local skill files |
| `history` | Show conversation summary |
| `clear` | Clear conversation history |
| `edit` | Open `prompt.txt` in `$EDITOR` |
| `reload` | Reload skill files from disk |
| `help` / `h` | Show all commands |
| `exit` / `quit` | Quit |

## Project Structure

```
claude_chat/
├── claude_chat.py          # Main application
├── prompt.txt              # Your prompts go here
├── pyproject.toml          # Project configuration
├── requirements.txt        # Pip dependencies
├── skills/
│   ├── coding.md           # Coding skill example
│   ├── research.md         # Research skill example
│   └── writing.md          # Writing skill example
├── outputs/                # Markdown response exports
├── prompt_images/          # Image attachments (created on demand)
├── prompt_pdfs/            # PDF attachments (created on demand)
├── prompt_files/           # File attachments (created on demand)
└── .conversation_history.json  # Persisted conversation state
```

## Requirements

- Python 3.12+
- `anthropic>=0.96.0`

## License

MIT
