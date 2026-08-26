# GitHub Issue AI Agent

An AI agent that analyzes GitHub issues, identifies relevant code, and generates fixes as pull requests.

## What It Does

1. **Fetches** the GitHub issue (title + description)
2. **Clones** the repository into an isolated workspace
3. **Analyzes** the repository structure
4. **Selects** relevant files using LLM intelligence
5. **Generates** exact search/replace edits from the selected files
6. **Builds** the unified diff locally from the real checkout
7. **Validates** the locally-generated patch applies cleanly
8. **Runs** existing tests (if available)
9. **Optionally** creates a branch and opens a pull request

## Architecture

```
GitHub Issue URL
       │
       ▼
┌──────────────────┐
│  GitHub Client   │ ← Fetches issue + metadata
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│ Repo Cloner      │ ← Isolated workspace clone
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│ Repository       │ ← File tree + content extraction
│ Analyzer         │
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│ LLM Client       │ ← File selection + patch generation
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│ Patch Applicator │ ← Validates + applies diff
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│ Test Runner      │ ← Runs project tests
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│ Git Publisher    │ ← feature branch + commit + push
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│ PR Creator       │ ← Optional pull request
└──────────────────┘
```

### Design Decisions

**Architecture**: Single-agent pipeline with clear stages. Each module is independent and testable.

**Context Management**: Instead of sending the entire codebase, the agent:
1. Gets a compact file tree
2. Uses LLM to select only relevant files
3. Sends the selected source files as authoritative context

**Patch Model**:
- Changes happen in an isolated workspace directory
- The LLM never writes a unified diff
- The LLM returns exact search/replace edits
- Python applies those edits to an in-memory copy and generates the unified diff
- Git validates the locally-generated diff (`git apply --check --recount`)
- If an exact source snippet does not match, the agent can ask the LLM to repair the structured edit
- Dry-runs never modify the repository; `--apply` is required to apply changes
- Never executes arbitrary commands
- Changes go to a new branch (never main)
- PR requires explicit `--pr` flag

## Setup

### Prerequisites
- Python 3.10+
- Git

### Install

```bash
git clone <repo-url>
cd github-issue-agent
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Configure

```bash
cp .env.example .env
```

Edit `.env` with your credentials:

```bash
# GitHub token (https://github.com/settings/tokens/new)
GITHUB_TOKEN=ghp_xxxx

# LLM API key
# Free: Google Gemini (https://aistudio.google.com/apikey)
LLM_API_KEY=AIzaxxxx
LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
LLM_MODEL=gemini-2.0-flash
```

### Free LLM Options

| Provider | Model | Cost | Get Key |
|----------|-------|------|---------|
| Google | `gemini-2.0-flash` | Free | [aistudio.google.com](https://aistudio.google.com/apikey) |
| Google | `gemini-2.5-flash` | Free | [aistudio.google.com](https://aistudio.google.com/apikey) |
| OpenAI | `gpt-4o-mini` | Pay | [platform.openai.com](https://platform.openai.com/api-keys) |

## Usage

### Analyze an issue (dry-run)

```bash
python -m github_issue_agent --issue https://github.com/OWNER/REPO/issues/123
```

### Apply the patch

```bash
python -m github_issue_agent --issue https://github.com/OWNER/REPO/issues/123 --apply
```

### Apply, commit, and push a feature branch

```bash
python -m github_issue_agent --issue https://github.com/OWNER/REPO/issues/123 --apply
```

This creates `fix/issue-123`, applies the change there, runs detected tests, commits the result, and pushes the branch. The default branch is never modified or pushed by the agent.

### Create a pull request

```bash
python -m github_issue_agent --issue https://github.com/OWNER/REPO/issues/123 --apply --pr
```

This uses the already-pushed feature branch and opens a PR against the repository's default branch.

### JSON output

```bash
python -m github_issue_agent --issue https://github.com/OWNER/REPO/issues/123 --output json
```

### Patch only

```bash
python -m github_issue_agent --issue https://github.com/OWNER/REPO/issues/123 --output patch
```

## Example Output

```
============================================================
GitHub Issue Agent Report
============================================================
Issue: https://github.com/example/repo/issues/42
Time: 2024-01-15T10:30:00

Title: #42 Fix calculator negative numbers

Steps completed:
  ✓ fetched_issue
  ✓ cloned_repository
  ✓ analyzed_repository
  ✓ selected_files
  ✓ read_files
  ✓ generated_patch
  ✓ validated_patch

Relevant files:
  - calculator.py
  - test_calculator.py

Root Cause:
  The subtract function doesn't handle negative operands

Files to modify:
  - calculator.py

Patch:
--- a/calculator.py
+++ b/calculator.py
@@ -15,7 +15,7 @@
 def subtract(a, b):
-    return a - b
+    return a + (-b)

Explanation:
  Fixed the subtraction operator for negative numbers

============================================================
Result: SUCCESS
============================================================
```

## Project Structure

```
github_issue_agent/
├── __init__.py        # Package info
├── config.py          # Configuration from env
├── github_client.py   # GitHub API operations
├── repository.py      # Repo analysis + file handling
├── llm_client.py      # LLM integration
├── agent.py           # Main workflow orchestrator
└── cli.py             # Command-line interface

.github/
└── .gitignore

.env.example           # Config template
requirements.txt       # Dependencies
pyproject.toml         # Package config
README.md              # This file
```

## Extending

### Add new LLM providers

Update `.env`:

```bash
# OpenRouter
LLM_BASE_URL=https://openrouter.ai/api/v1
LLM_MODEL=openai/gpt-4o-mini

# Local server (Ollama, vLLM, etc.)
LLM_BASE_URL=http://localhost:11434/v1
LLM_MODEL=llama3
```

### Add test detection

Edit `repository.py` → `run_tests()` to support your framework.

### Custom patch formats

Edit `llm_client.py` → `generate_patch()` to change how patches are generated.

## Limitations

- Patch generation uses exact-source search/replace edits; Python builds and validates the Git diff
- Free tier LLMs have token limits
- No AST-aware code analysis
- No persistent memory across issues

## License

MIT
