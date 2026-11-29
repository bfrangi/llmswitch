# llmswitch

One local endpoint in front of every LLM server you use. Claude Code can then work
with Anthropic's models, a local Ollama, a remote Ollama, Google's Gemini API, or any
OpenAI-compatible server, and switch between them by model name.

```
                   ┌──────────────────────── llmswitch gateway (127.0.0.1:11436) ──────────────────┐
 Claude Code ────► │  POST /v1/messages   model: "workstation/qwen3-coder:30b"                      │
 ANTHROPIC_BASE_URL│        │                                                                       │
                   │        ▼  route by model name                                                  │
                   │   claude-*       ─────► api.anthropic.com         (your login, untouched)      │
                   │   local/…        ─────► http://127.0.0.1:11434    (Ollama on this machine)     │
                   │   workstation/…  ─────► http://127.0.0.1:11435 ──ssh tunnel──► another machine │
                   │   other/…        ─────► https://host/v1           (OpenAI-style, translated)   │
                   │   gemini-key/…   ─────► Gemini API                (Google's API, translated)   │
                   └────────────────────────────────────────────────────────────────────────────────┘
```

The gateway speaks the Anthropic Messages API. Upstreams that speak it too (Anthropic,
Ollama, and most current local servers) are plain pass-throughs: the request goes out
unchanged except for the model name, and the response streams back byte for byte.
Google's Gemini API and upstreams that only speak OpenAI chat completions get translated
both ways.

Which servers exist, where they are, and how to reach them is all defined in one
configuration file.

## Install

Linux or macOS with Python 3.10+ and [`uv`](https://github.com/astral-sh/uv); `ssh` for
tunnels; [Claude Code](https://code.claude.com) as the client (tested with 2.1.286).
Windows is not supported.

```bash
uv tool install git+https://github.com/bfrangi/llmswitch   # or `uv tool install .` from a clone
llmswitch init                    # writes ~/.config/llmswitch/config.yaml
$EDITOR ~/.config/llmswitch/config.yaml
llmswitch                         # starts what is needed, shows the model picker, launches Claude Code
```

llmswitch keeps itself up to date from the project's tagged releases. Once a day the launcher
looks for a newer `v<version>` tag, in the background so a launch never waits; with the default
`updates: auto`, an install made with `uv tool` (or pipx) installs it there and then, and the
next launch says so and replaces the gateway once no session has a request in progress.
`updates: notify` only says a release is out, `updates: off` never looks, and
`llmswitch update` (`--check` to just look) does it on demand. A clone installed with
`uv tool install .` is never touched: pull it, then `uv tool install --reinstall .`, or install
it once with `--editable` so that `llmswitch restart` is all a change needs.

`llmswitch init` pre-fills a `local` provider if an Ollama answers on this machine, and
leaves commented examples for a tunnelled remote machine and an OpenAI-style server.

[config.example.yaml](config.example.yaml) is exactly what `llmswitch init` writes when a
local Ollama is detected.

## Daily use

```bash
llmswitch                                    # picker, then Claude Code
llmswitch --model workstation/qwen3-coder:30b     # skip the picker
llmswitch --resume                           # anything it does not know is passed to Claude Code
llmswitch --model local/qwen3:14b -p "summarise this repo"
llmswitch models                             # everything the gateway can route, grouped by provider
llmswitch status                             # gateway, tunnels, providers
llmswitch down                               # stop the gateway and the tunnels
```

Inside Claude Code, `/model` lists every routable model below the built-in Claude rows,
because the launcher hands Claude Code the lineup through its `--settings` flag; typing
`/model workstation/qwen3-coder:30b` works too.

![llmswitch model picker](docs/picker.png)

The launcher picker filters as you type: every word must occur in the provider, model id,
display name, or description, and initials match too (`g4c` finds `gemini-4-carbon`). The
arrows (or Ctrl-P / Ctrl-N, PgUp / PgDn) move, Enter launches, and Esc clears the search, then
quits; the bottom line shows the exact `claude --model ...` that Enter runs. Its first row,
selected from the start, is the default: Enter straight away starts Claude Code with its own
default model (or `claude.default_model`), which goes to Anthropic through the gateway.
Without a terminal curses can drive, the picker falls back to a numbered list.
Switching models mid-session keeps the launch environment of the model you started
with (background-task pin, context window), so start a new session when that matters.

The gateway and the tunnels stay up after Claude Code exits and are reused by the
next launch, so several sessions can share them. `llmswitch restart` reloads the config.

### Model names

| You write                     | Routed to                                   | Rule          |
| ----------------------------- | ------------------------------------------- | ------------- |
| `workstation/qwen3-coder:30b`      | provider `workstation`, model `qwen3-coder:30b`  | prefix        |
| `claude-opus-5-5`, `sonnet`   | the provider whose `match` globs fit        | match         |
| `qwen3:14b`                   | the one provider that lists it              | discovered    |
| anything else                 | the provider with `default: true`, if any   | default       |

A bare name present on two providers is an error that names both candidates.
Aliases such as `opus` are expanded by Claude Code itself before they reach the gateway.

## Configuration

`~/.config/llmswitch/config.yaml`, or `$LLMSWITCH_CONFIG`, or `--config PATH`. Strings may use
`${VAR}` and `${VAR:-default}`. Unknown keys are rejected, so typos surface at once.

```yaml
gateway:
  host: 127.0.0.1            # bind address (default). Keep loopback: your Anthropic login passes through here.
  port: 11436
  # state_dir: ~/.local/state/llmswitch     # logs, pidfile, tunnel sockets
  # discovery_ttl: 30                    # seconds a provider's model list is cached
  # discovery_timeout: 5                 # per-provider listing timeout
  # connect_timeout: 10                  # upstream TCP connect timeout
  # log_level: info

tunnels:
  workstation:
    ssh: workstation                          # anything `ssh` accepts
    forward: 11435:localhost:11434       # `ssh -L` syntax; a list is fine
    # timeout: 5                         # connect timeout in seconds (default: 5)
    # options: ["-J", "bastion"]         # extra ssh arguments

providers:                               # a mapping (or a list with `name:` keys); order is picker order
  anthropic:
    protocol: anthropic                  # anthropic | openai | gemini
    base_url: https://api.anthropic.com  # for `openai`, include the /v1 the server expects
    auth: passthrough                    # passthrough | none (default) | api_key: ...  | {mode: key, key: ..., header: ...}
    match: ["claude-*"]                  # bare names routed here
    models:                              # ollama | openai | anthropic | gemini | none | a list | {source, static, include, exclude}
      - {id: default, bare: true, description: "Claude Code's own choice"}
      - {id: opus, bare: true}
    # default: true                      # catch-all for unknown bare names
    # headers: {x-tenant: team}          # always added upstream
    compat:                              # request surgery for upstreams that refuse what they don't know
      drop_block_fields: {tool_use: [thoughtSignature]}   # conversation fields to remove, by content block type
      drop_unsigned_thinking: true       # leave out thinking blocks with no signature (other models wrote them)
    #   drop_fields: [context_management]
    #   drop_tool_fields: [strict, defer_loading]
    #   drop_headers: [anthropic-beta]
    #   rename_fields: {max_tokens: max_completion_tokens}
    #   set_fields: {reasoning_effort: high}
    #   system_as_message: true          # send the system prompt as a leading system-role message
  google:                                # Google models (Gemini / Antigravity via antigravity-claude-proxy)
    protocol: anthropic
    base_url: http://127.0.0.1:8080
    models: anthropic                    # discovers models via /v1/models
    match: ["gemini-*"]                  # bare gemini-* names route here without a prefix
    compat:
      system_as_message: true            # see "Google models" below
    launch:
      env:
        CLAUDE_CODE_MAX_CONTEXT_TOKENS: "1048576"   # 1M context window for Gemini models
  workstation:
    protocol: anthropic
    base_url: http://127.0.0.1:11435
    tunnel: workstation                       # opened before the gateway talks to it
    models: ollama                       # GET /api/tags
    launch:                              # environment for Claude Code when a model from here is chosen
      env:
        CLAUDE_CODE_TOTAL_TOKENS_REMINDER: "off"
        CLAUDE_CODE_AUTO_MODE_SERVER: "0"
        CLAUDE_CODE_MAX_CONTEXT_TOKENS: "{details.context_length}"   # {model} {upstream_model} {provider} {details.<key>};
                                                                     # a placeholder with no value drops the variable

updates: auto                            # auto | notify | off, or {mode: auto, check_hours: 24}

claude:
  command: claude
  args: []                               # always passed to Claude Code
  env: {}                                # for every launch; placeholders work here too
  default_model: null                    # what Enter in the picker means; null = Claude Code decides
  model_picker: true                     # add every routable model to Claude Code's /model picker
```

### Credentials

- `auth: passthrough` forwards the client's `Authorization` and `x-api-key` headers as
  received. Use it for Anthropic so a Claude subscription login keeps working; the
  `anthropic-beta` header it depends on is forwarded as well.
- `api_key: ...` strips the client's credentials and sends the provider's own key,
  as `x-api-key` for `anthropic`, `Authorization: Bearer` for `openai`, and
  `x-goog-api-key` for `gemini`. `auth: {mode: key, key: ..., header: ...}` picks the
  header instead (`x-api-key`, `authorization`, or `x-goog-api-key`).
- The default, `none`, strips the client's credentials. Your Anthropic token never
  reaches a server you did not mark `passthrough`.

The gateway has no authentication of its own. It listens on loopback by default, so only
processes on this machine can use it, and they can reach your Ollama servers through it
exactly as they could directly; Anthropic still requires the caller's own credentials.
Binding to `0.0.0.0` hands that access to the whole network.

### Remote machines

A tunnel is the zero-setup option: it needs only `ssh` access, and the gateway manages it
as an SSH control-master session (`llmswitch status` sees it, `llmswitch down` closes it,
`--force` replaces a stale one). Tunnels use a configurable `timeout` (default 5s) via SSH
`ConnectTimeout`; if a remote machine is offline, the launcher warns and continues startup
without hanging.

If both machines are already on a private network such as Tailscale, you can skip the tunnel:
make the remote server listen on that network (`OLLAMA_HOST=<tailnet-ip>` for Ollama) and point
`base_url` at it directly.

### Google models (Gemini / Antigravity)

There are two routes to Google's models, and both can be configured at once.

**A Google subscription**, through
[antigravity-claude-proxy](https://github.com/badrisnarayanan/antigravity-claude-proxy)
(typically running on `http://127.0.0.1:8080`), which also serves Claude Opus/Sonnet 5.5 on
Antigravity. Set `protocol: anthropic`, `base_url: http://127.0.0.1:8080`, and
`models: anthropic` (or `antigravity`). Bare `gemini-*` models can be routed automatically via
`match: ["gemini-*"]`. If token counting is not implemented upstream (501), llmswitch converts it
to 404 so Claude Code falls back to estimating tokens locally.

Set `compat.system_as_message: true` on this provider. Google's Cloud Code backend answers a
request whose system prompt reads like Claude Code's with `429 RESOURCE_EXHAUSTED`, even with
quota left, and the proxy reports that as `You have exhausted your capacity on gemini-...` while
its dashboard still shows the quota available. The trigger is not a single phrase: several
unrelated paragraphs of Claude Code's prompt each set it off. With the option on, the gateway moves the system
prompt into the conversation as a leading `system`-role message (Claude Code already sends
such messages; the proxy passes them to Gemini as a user turn), and Gemini answers normally.

The proxy also leaves things in the conversation that Anthropic refuses after a `/model`
switch: a `thoughtSignature` field on Gemini's tool calls (`tool_use.thoughtSignature: Extra
inputs are not permitted`) and thinking blocks with no signature. The template's `anthropic`
provider removes both with `compat.drop_block_fields` and `compat.drop_unsigned_thinking`.
Thinking blocks the gateway signed for its own `gemini` provider never reach any other
provider, whatever the configuration.

**A Gemini API key**, straight to Google. `protocol: gemini` translates to Gemini's own
`generateContent` API rather than its OpenAI-compatible one, which cannot carry what Claude Code
needs:

```yaml
  gemini-key:
    protocol: gemini
    base_url: https://generativelanguage.googleapis.com/v1beta
    api_key: AIza...                     # sent as x-goog-api-key
    models:
      source: gemini                     # GET /models, keeping the models that can generate text
      include: ["gemini-4-*", "gemini-3.8-flash"]
```

Models are then addressed as `gemini-key/gemini-4-argon` and so on. For several keys, add one
provider per key; the provider name is what tells them apart in both pickers
(`work/gemini-3.8-flash`, `research/gemini-3.8-flash`). Claude Code's effort setting
picks Gemini's thinking level (`low`, `medium`, `high`; `xhigh` and `max` map to `high`), and
Gemini's thought summaries arrive as thinking blocks when Claude Code asks to see thinking. Tool
calls keep their thought signatures from one step to the next, which Gemini requires. Images
and PDFs go as inline data, and token counting uses Gemini's `countTokens`. Models whose listing
says they do not think get no thinking configuration, since Gemini rejects it for them. Anthropic
server tools (such as web search) and cache markers have no Gemini equivalent and are left out;
Gemini caches repeated prompt prefixes by itself and reports those reads as
`cache_read_input_tokens`.

### OpenAI-only servers

`protocol: openai` translates Anthropic requests into chat completions and back,
including streaming, tool calls, images, and system prompts. Anthropic-only
features (cache markers, thinking configuration, context management) are dropped.
Token counting is not available, so Claude Code estimates context usage itself.

## What Claude Code sees

- Tested with Claude Code 2.1.286. `CLAUDE_CODE_AUTO_MODE_SERVER` needs 2.1.271 or
  later; older versions ignore it.
- `llmswitch` sets `ANTHROPIC_BASE_URL` to the gateway and passes `--model` when you
  chose one. A value in your `~/.claude/settings.json` `env` block would override it.
- Requests to Anthropic go through with headers, body, and query string unchanged, so
  prompt caching, betas, usage headers, and error wording all behave as without a proxy.
- Claude Code treats a name it does not recognise as a current Claude model and sends
  its full feature set. Ollama ignores what it does not support; an upstream that
  rejects unknown fields gets the `compat` block above, or set
  `CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1` in that provider's `launch.env`.
- `/model` shows the gateway's models because `llmswitch` passes a `modelPicker` lineup
  with `--settings` at launch. Claude Code uses one lineup source at a time, so if you
  keep your own `modelPicker` in `~/.claude/settings.json`, set `claude.model_picker:
  false` or pass your own `--settings`. Claude Code's built-in gateway discovery
  (`CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1`) is not a substitute: it needs a
  credential variable rather than a login, and only keeps ids containing `claude`.
- Claude Code does not know names like `workstation/qwen3-coder:30b`, so it assumes a 200k
  context window and says so once at startup. The template's `launch.env` sets
  `CLAUDE_CODE_MAX_CONTEXT_TOKENS` from the model's reported window. Background tasks
  such as session titles already follow the main model through a gateway, so nothing
  else needs pinning. Avoid pinning the `ANTHROPIC_DEFAULT_*_MODEL` slots to a local
  model: Claude Code resolves its `/model` rows and its safety classifier through them,
  so Opus, Sonnet, and Haiku would silently become that model and its own row vanish.
- Auto mode's safety classifier must run on a Claude model, so it goes to Anthropic
  through the gateway even while you work on a local model. That makes auto mode
  depend on Anthropic access. The template sets `CLAUDE_CODE_AUTO_MODE_SERVER=0` so
  Claude Code does not first wait for a review verdict a local server never produces.
  To send nothing to Anthropic, launch with `--permission-mode acceptEdits`.
- Local models need a large context window: Claude Code's system prompt alone is
  tens of thousands of tokens. Ollama sizes the window from the server's memory
  (4k below 24 GiB) unless `OLLAMA_CONTEXT_LENGTH` is set on the server, for example
  `OLLAMA_CONTEXT_LENGTH=65536 ollama serve`. It cannot be set per request through the
  Anthropic API. `curl http://host:11434/api/ps` shows the window a loaded model got.

## Command reference

| Command | What it does |
| --- | --- |
| `llmswitch [--model M] [--force] [--no-picker] [--config P] [claude args]` | ensure tunnels and gateway, pick a model, `exec` Claude Code (the default command) |
| `llmswitch claude [...]` | the same, spelled out |
| `llmswitch init [--force]` | write the starter config |
| `llmswitch up [--force]` / `down` / `restart` | manage tunnels and the gateway |
| `llmswitch status [--json]` | gateway, tunnels, providers (probes directly when the gateway is down) |
| `llmswitch models [--json] [--offline]` | every routable model |
| `llmswitch logs [-n N] [-f]` | gateway log (`~/.local/state/llmswitch/gateway.log`) |
| `llmswitch gateway [--host H] [--port P]` | run the gateway in the foreground |
| `llmswitch config [--edit]` | config path and validity |
| `llmswitch update [--check]` | install the newest tagged release now (or only say whether there is one) |

Gateway endpoints: `POST /v1/messages`, `POST /v1/messages/count_tokens`, `GET /v1/models`,
`HEAD /api/hello`, `GET /healthz`, `GET /llmswitch/models?refresh=1`, `POST /llmswitch/refresh`.

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `port 11436 is in use by ...` | something else owns the gateway port; `llmswitch up --force` replaces an old llmswitch, otherwise change `gateway.port` |
| `tunnel 'x': local port ... in use by ssh` | a tunnel from before; `llmswitch up --force` |
| `model 'foo' is not served by any provider` | `llmswitch models` shows the names; use `<provider>/<model>` |
| Claude Code shows a 401 on Claude models | the Anthropic provider must have `auth: passthrough`; check `/status` inside Claude Code shows the gateway URL and your login |
| Local model answers are cut short or forgetful | raise the server's context length (see above) |
| `400 ... Extra inputs are not permitted` from a non-Anthropic upstream | add a `compat.drop_fields` entry naming the field |
| `400 messages.N.content.M.tool_use.thoughtSignature: Extra inputs are not permitted` after switching from Gemini to Claude | add the `compat` block from the template's `anthropic` provider (`drop_block_fields`, `drop_unsigned_thinking`) |
| `RESOURCE_EXHAUSTED: You have exhausted your capacity on gemini-...` while the proxy's dashboard shows quota left | set `compat.system_as_message: true` on the antigravity provider (see "Google models") |
| Nothing happens, then a timeout | `llmswitch logs -n 50` shows the upstream the request went to |
| `... is temporarily unavailable, so auto mode cannot determine the safety of ...` | the classifier was routed to a local model and queued behind your turn; remove any `ANTHROPIC_DEFAULT_*_MODEL` pins from `launch.env` so it reaches Anthropic |
| `/model` highlights Sonnet while a local model answers, or the local model has no row | an `ANTHROPIC_DEFAULT_SONNET_MODEL` pin made the Sonnet row resolve to it; remove the pin |

## Extending

A provider class implements a wire protocol, not a vendor: subclass
`llmswitch.providers.base.Provider`, set `protocol = "myproto"`, implement `discover`,
`messages`, and `count_tokens`, and register it under the `llmswitch.providers`
entry-point group in your own package. `protocol: myproto` then works in the config.

## Development

```bash
uv sync --group dev
uv run pytest
uv run ruff check llmswitch tests scripts && uv run ruff format llmswitch tests scripts
uv run python scripts/screenshot.py                                  # regenerate docs/picker.png
uv run llmswitch gateway --config config.example.yaml --port 11499   # foreground, verbose
```

Design notes live in [docs/DESIGN.md](docs/DESIGN.md). CI runs ruff and pytest on Python 3.10 to 3.13.

To release, set the new version in `llmswitch/__init__.py` (the only place it lives), commit,
and push a matching tag: `git tag v0.4.0 && git push origin main v0.4.0`. Installs pick it up
within a day; `gh release create v0.4.0 --generate-notes` adds release notes if you want them.

Layout: `llmswitch/config.py` (schema and loader), `llmswitch/catalog.py` (discovery and routing),
`llmswitch/providers/` (`anthropic` pass-through, `openai` and `gemini` translation, `events`
for the response blocks both translators build, discovery sources),
`llmswitch/gateway.py` (FastAPI app), `llmswitch/tunnels.py` and `llmswitch/daemon.py` (process
management), `llmswitch/picker.py`, `llmswitch/updates.py` (self-update from tagged releases),
`llmswitch/cli.py` (both entry points).
