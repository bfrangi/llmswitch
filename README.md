# llmswitch

One local Anthropic-compatible gateway in front of every LLM server you use. Launch [Claude Code](https://code.claude.com) against Anthropic, a local or SSH-tunnelled Ollama, Google's Gemini API, or any OpenAI-compatible server — picking a model at startup or switching mid-conversation with `/model`.

![llmswitch model picker](docs/picker.png)

## How it works

- **Pick at launch or switch mid-session.** Typing `llmswitch` opens a searchable terminal picker (`g4c` matches `gemini-4-carbon`) and passes every routable model into Claude Code's `/model` menu. When you switch between Gemini, Ollama, and Claude in the same chat, the gateway scrubs incompatible thinking blocks and tool metadata automatically.
- **Pass-through where possible, native translation where needed.** Upstreams that speak `/v1/messages` natively (Anthropic, Ollama 0.14+, vLLM, LM Studio) stream byte for byte with your Anthropic login kept strictly on `passthrough` providers. Google's Gemini API (`generateContent`, keeping thought signatures across tool calls) and OpenAI chat-completions servers are translated both ways, and Claude Code's Auto Mode safety checks (`safeguards` / `safeguard_results`) work across every provider.
- **Shared background daemon, SSH tunnels, and quiet updates.** One lightweight loopback daemon and optional `ssh -L` control-master tunnels stay up across sessions (`llmswitch status`, `llmswitch down`), and tagged releases install in the background without interrupting active streams.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture-dark.svg">
  <img alt="Claude Code sends /v1/messages requests to the local llmswitch gateway, which routes by model name to Anthropic, local or SSH-tunnelled Ollama, or translated Gemini and OpenAI APIs." src="docs/architecture-light.svg">
</picture>

## Install

Requires Linux or macOS, Python 3.10+, [`uv`](https://github.com/astral-sh/uv), and `claude` on `PATH` (`ssh` for remote tunnels).

```bash
uv tool install git+https://github.com/bfrangi/llmswitch
llmswitch init                    # writes ~/.config/llmswitch/config.yaml (auto-detects local Ollama)
$EDITOR ~/.config/llmswitch/config.yaml
llmswitch                         # starts tunnels & gateway, opens the picker, launches Claude Code
```

Installs made with `uv tool` (or `pipx`) check for newer `v<version>` release tags once a day in the background and upgrade automatically (`updates: auto | notify | off`; run `llmswitch update` anytime).

## Daily use

```bash
llmswitch                                       # interactive picker, then Claude Code
llmswitch --model workstation/qwen3-coder:30b   # skip the picker
llmswitch --resume                              # unknown flags go straight to Claude Code
llmswitch --model local/qwen3:14b -p "summarise this repo"
llmswitch status                                # gateway, SSH tunnels, and provider health
llmswitch models                                # every routable model grouped by provider
llmswitch restart                               # reload ~/.config/llmswitch/config.yaml
llmswitch down                                  # stop the gateway and close SSH tunnels
```

In the launch picker, type space-separated words or segment initials to filter, move with `↑`/`↓` (or `Ctrl-P`/`Ctrl-N`, `PgUp`/`PgDn`), press `Enter` to launch (`default` lets Claude Code pick its own default model), or `Esc` to clear/quit. Inside a running Claude Code session, `/model` switches models at any time.

| Model name | Routed to | Rule |
| --- | --- | --- |
| `workstation/qwen3-coder:30b` | provider `workstation`, model `qwen3-coder:30b` | `<provider>/<model>` prefix |
| `claude-opus-5-5`, `sonnet` | first provider whose `match` globs fit | `match` |
| `qwen3:14b` | the single provider whose catalog lists it | discovered |
| anything else | the provider marked `default: true`, if any | fallback |

## Common setups

`llmswitch init` writes [config.example.yaml](config.example.yaml) with `anthropic` (`auth: passthrough`) and `local` Ollama ready to go. Add as many providers as you want under `providers:` in `~/.config/llmswitch/config.yaml`:

### Remote Ollama over SSH

```yaml
tunnels:
  workstation:
    ssh: workstation                    # any ~/.ssh/config host or user@host
    forward: 11435:localhost:11434

providers:
  workstation:
    protocol: anthropic
    base_url: http://127.0.0.1:11435
    tunnel: workstation
    models: ollama
    launch:
      env:
        CLAUDE_CODE_TOTAL_TOKENS_REMINDER: "off"
        CLAUDE_CODE_MAX_CONTEXT_TOKENS: "{details.context_length}"
```

*(On a private network like Tailscale, omit `tunnels:` and point `base_url` straight at the remote host.)*

### Google Gemini (API key or subscription proxy)

```yaml
providers:
  # Direct Gemini API key (add one provider block per key to tell them apart in the picker)
  gemini-key:
    protocol: gemini
    base_url: https://generativelanguage.googleapis.com/v1beta
    api_key: ${GEMINI_API_KEY}
    models:
      source: gemini
      include: ["gemini-*"]
    launch:
      env:
        CLAUDE_CODE_MAX_CONTEXT_TOKENS: "{details.context_length}"

  # Or a Google subscription via antigravity-claude-proxy on :8080
  google:
    protocol: anthropic
    base_url: http://127.0.0.1:8080
    models: anthropic
    match: ["gemini-*"]
    compat:
      system_as_message: true           # avoids Cloud Code false 429s on Claude Code's system prompt
    launch:
      env:
        CLAUDE_CODE_MAX_CONTEXT_TOKENS: "1048576"
```

### Any OpenAI-compatible server

```yaml
providers:
  openrouter:
    protocol: openai
    base_url: https://openrouter.ai/api/v1
    api_key: ${OPENROUTER_API_KEY}
    models: openai
```

For the full configuration schema, `compat` options, Ollama context-length sizing, Claude Code environment details, and troubleshooting, see **[docs/CONFIGURATION.md](docs/CONFIGURATION.md)**.

## Commands

| Command | Description |
| --- | --- |
| `llmswitch [--model M] [--force] [--no-picker] [--config P] [claude args]` | start tunnels & gateway if needed, pick a model, `exec` Claude Code |
| `llmswitch init [--force]` | write starter `~/.config/llmswitch/config.yaml` |
| `llmswitch up [--force]` / `down` / `restart` | start, stop, or reload tunnels and the gateway |
| `llmswitch status [--json]` | show gateway, tunnel, and provider health |
| `llmswitch models [--json] [--offline]` | list every routable model |
| `llmswitch logs [-n N] [-f]` | view or follow `~/.local/state/llmswitch/gateway.log` |
| `llmswitch gateway [--host H] [--port P]` | run the gateway in the foreground |
| `llmswitch config [--edit]` | print config path and validate schema |
| `llmswitch update [--check]` | check for or install the newest tagged release |

## Documentation

- **[Configuration and troubleshooting](docs/CONFIGURATION.md)** — full YAML reference, `compat` scrubbing, provider specifics, Claude Code interaction, and troubleshooting table.
- **[Design notes](docs/DESIGN.md)** — architectural rationale, stateless signature handling, and upstream compatibility notes.
- **[CLAUDE.md](CLAUDE.md)** — module map, coding conventions, test/lint/screenshot commands, and release workflow for contributors and coding agents.
