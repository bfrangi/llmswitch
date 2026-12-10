# CLAUDE.md

Guidance for Claude Code and other coding agents working on `llmswitch`.

## Overview

`llmswitch` is a local Anthropic Messages API gateway and launcher for Claude Code. It sits at a single loopback URL (`127.0.0.1:11436` by default), discovers models across configured upstreams, presents a full-screen curses picker at launch (plus injects `/model` options via `--settings`), and routes every `/v1/messages` request by model name.

Read [docs/DESIGN.md](docs/DESIGN.md) for architectural rationale and upstream verification notes, and [docs/CONFIGURATION.md](docs/CONFIGURATION.md) for the full configuration schema and provider compatibility rules.

## Core invariants

- **Nothing vendor-, host-, port-, or model-specific hardcoded in Python.** Hosts, ports, model globs, environment variables (`launch.env`), and compatibility tweaks belong in user config (`config.example.yaml` / `llmswitch/init_template.py`), never baked into routing or launcher logic.
- **Pass-through when possible, stateless always.** `AnthropicProvider` forwards raw bytes unchanged when no `compat` or foreign-signature scrubbing applies. Cross-model conversation cleanup (`Provider.prepare` in `llmswitch/providers/base.py`) and Gemini thought-signature round-tripping (`llmswitch.<owner>:` prefixes) keep zero server-side session state.
- **Never interrupt active streams.** `TrackActivity` in `llmswitch/gateway.py` counts in-flight `/v1/messages` requests until the final streamed chunk (`more_body == False`); `GatewayManager.replace_if_outdated()` only restarts an older daemon when `active_requests == 0`.
- **Never pin `ANTHROPIC_DEFAULT_*_MODEL` in starter templates.** Claude Code resolves built-in `/model` rows and its auto-mode safety classifier through those slots.
- **Repository privacy.** Never commit personal hostnames, private provider names, email addresses, or credentials into code, tests, fixtures, screenshots, or commit messages.

## Module map

- `llmswitch/__init__.py` — single source of truth for `__version__`
- `llmswitch/config.py` — strict YAML schema, `${VAR}` expansion, dataclasses
- `llmswitch/init_template.py` — `llmswitch init` starter template generator
- `llmswitch/catalog.py` — cached model discovery and `<provider>/<model>` / `match` / discovered / default routing
- `llmswitch/providers/base.py` — `Provider` ABC, `Incoming`, stateless `prepare()` history scrubbing
- `llmswitch/providers/anthropic.py` — byte-preserving `/v1/messages` pass-through
- `llmswitch/providers/gemini.py` — native Gemini `generateContent` / `countTokens` translator with thought-signature preservation
- `llmswitch/providers/openai.py` — OpenAI chat completions translator
- `llmswitch/providers/events.py` — shared content-block builder (`MessageStream` / `MessageBuilder`)
- `llmswitch/providers/discovery.py` — `ollama`, `anthropic`, `openai`, and `gemini` catalog discovery
- `llmswitch/safeguards.py` — gateway-side Auto Mode `safeguards` / `safeguard_results` evaluator for upstreams without native server-side review
- `llmswitch/gateway.py` — FastAPI app, `TrackActivity` middleware, `/v1/messages`, `/healthz`, `/llmswitch/*`
- `llmswitch/daemon.py` & `llmswitch/tunnels.py` — background uvicorn daemon and SSH control-master tunnels
- `llmswitch/picker.py` — pure `Picker` state machine + stdlib `curses` TUI + plain numbered fallback
- `llmswitch/updates.py` — detached `git ls-remote --tags` release checker and `uv tool` / `pipx` self-updater
- `llmswitch/cli.py` — CLI subcommands and `claude` launcher (`exec`)
- `scripts/screenshot.py` — renders `docs/picker.png` from a real PTY + `@xterm/xterm` in headless Chrome (skips Chrome when the `@xterm/headless` cell-grid digest stored in `docs/picker.png` is unchanged)

## Code and git conventions

- **Modern Python (`>=3.10`)**: always start modules with `from __future__ import annotations`, place annotation-only imports inside `if TYPE_CHECKING:` blocks (`ruff` `TC` rules with `strict = true`; `fastapi`/`starlette` are exempt), prefer `pathlib.Path` over `os.path`, and use dataclasses for structured config/state.
- **Lint and test before committing**:
  ```bash
  uv run ruff check --fix --unsafe-fixes llmswitch tests scripts
  uv run ruff format llmswitch tests scripts
  uv run pytest
  ```
- **Picker UI changes**: run `uv run python scripts/screenshot.py` locally (or let `.github/workflows/screenshot.yml` update `docs/picker.png` on `main`).
- **Commits**: write concise plain-sentence commit messages (for example, `Drop model descriptions that only repeat the display name`). Do **not** use conventional-commit prefixes (`feat:`, `fix:`, `refactor:`) and do **not** append `Co-Authored-By` or other attribution trailers.
- **Releases**: bump `__version__` in `llmswitch/__init__.py`, commit, tag `v<major>.<minor>.<patch>`, and push `main` + the tag.
