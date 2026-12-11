# Configuration and troubleshooting

`llmswitch` reads `~/.config/llmswitch/config.yaml` by default (overridden by `$LLMSWITCH_CONFIG` or `--config PATH`). Run `llmswitch init` to generate a starter file, `llmswitch config` to validate it, and `llmswitch restart` after editing so a running gateway reloads it.

Strings anywhere in the file may use `${VAR}` and `${VAR:-default}` environment expansion. Unknown keys are rejected on load so typos surface immediately.

For a minimal working starter, see [config.example.yaml](../config.example.yaml).

---

## Full schema

```yaml
gateway:
  host: 127.0.0.1            # bind address (default). Keep loopback: your Anthropic login passes through here.
  port: 11436
  # state_dir: ~/.local/state/llmswitch   # logs, pidfile, tunnel sockets, update state
  # discovery_ttl: 30                     # seconds a provider's model list is cached
  # discovery_timeout: 5                  # per-provider listing timeout in seconds
  # connect_timeout: 10                   # upstream TCP connect timeout in seconds
  # log_level: info

tunnels:
  workstation:
    ssh: workstation                      # anything `ssh` accepts (alias from ~/.ssh/config or user@host)
    forward: 11435:localhost:11434        # `ssh -L` syntax; a list of forwards is accepted too
    # timeout: 5                          # SSH ConnectTimeout in seconds (default: 5)
    # options: ["-J", "bastion"]          # extra ssh arguments

providers:                                # mapping (or list with `name:` keys); order sets picker order
  anthropic:
    protocol: anthropic                   # anthropic | openai | gemini
    base_url: https://api.anthropic.com   # for `openai`, include the `/v1` the server expects
    auth: passthrough                     # passthrough | none (default) | {mode: key, key: ..., header: ...}
    match: ["claude-*"]                   # bare model names routed here without a `<provider>/` prefix
    models:                               # ollama | openai | anthropic | gemini | none | list | {source, static, include, exclude}
      - {id: default, bare: true, description: "whatever Claude Code would pick on its own"}
      - {id: opus, bare: true, description: "alias resolved by Claude Code"}
      - {id: sonnet, bare: true, description: "alias resolved by Claude Code"}
      - {id: haiku, bare: true, description: "alias resolved by Claude Code"}
    # default: true                       # catch-all provider for unknown bare model names
    # headers: {x-tenant: team}           # extra HTTP headers always sent upstream
    compat:                               # request scrubbing for upstreams that reject foreign fields
      drop_block_fields: {tool_use: [thoughtSignature]}   # strip fields from conversation content blocks by block type
      drop_unsigned_thinking: true        # drop thinking blocks lacking an Anthropic signature
    #   drop_fields: [context_management]                 # strip top-level JSON fields
    #   drop_tool_fields: [strict, defer_loading]         # strip fields from tool definitions
    #   drop_headers: [anthropic-beta]                    # strip incoming HTTP headers
    #   rename_fields: {max_tokens: max_completion_tokens}
    #   set_fields: {reasoning_effort: high}
    #   system_as_message: true           # move top-level `system` into a leading `system`-role message
    #   drop_empty_enum_values: true      # take "" out of tool input_schema `enum` lists

  google:                                 # Google subscription via antigravity-claude-proxy
    protocol: anthropic
    base_url: http://127.0.0.1:8080
    models: anthropic                     # GET /v1/models
    match: ["gemini-*"]
    compat:
      system_as_message: true             # avoids false 429 RESOURCE_EXHAUSTED on Claude Code's system prompt
      drop_empty_enum_values: true        # Google rejects "" in tool schema enums
    launch:
      env:
        CLAUDE_CODE_MAX_CONTEXT_TOKENS: "1048576"

  gemini-key:                             # Google Gemini API with an API key, spoken natively
    protocol: gemini
    base_url: https://generativelanguage.googleapis.com/v1beta
    api_key: ${GEMINI_API_KEY}            # shorthand for auth: {mode: key, key: ..., header: x-goog-api-key}
    models:
      source: gemini                      # GET /models, keeping models that support generateContent
      include: ["gemini-*"]
      # exclude: ["*-tts*"]
    launch:
      env:
        CLAUDE_CODE_MAX_CONTEXT_TOKENS: "{details.context_length}"

  workstation:                            # Ollama on another machine via the SSH tunnel above
    protocol: anthropic
    base_url: http://127.0.0.1:11435
    tunnel: workstation
    models: ollama                        # GET /api/tags
    launch:                               # applied when a model from this provider is chosen at launch
      env:
        CLAUDE_CODE_TOTAL_TOKENS_REMINDER: "off"
        CLAUDE_CODE_MAX_CONTEXT_TOKENS: "{details.context_length}"
        # Supported placeholders: {model}, {upstream_model}, {provider}, {details.<key>}.
        # Any variable whose placeholder resolves to empty/null is omitted rather than set to "".

safeguards:                               # true (default) | off | "<provider>/<model>", or mapping:
  enabled: true                           # evaluate Auto Mode safeguards when an upstream omits safeguard_results
  model: null                             # optional fast/light classifier model (e.g. gemini-key/gemini-3.5-flash-lite); null = turn's model
  timeout: 15                             # per-check classifier timeout in seconds

updates: auto                             # auto | notify | off, or {mode: auto, check_hours: 24}

claude:
  command: claude
  args: []                                # extra CLI flags always passed to Claude Code
  env: {}                                 # environment variables applied to every launch (placeholders work here too)
  default_model: null                     # model used when pressing Enter on `default`; null lets Claude Code choose
  model_picker: true                      # inject routable models into Claude Code's `/model` picker via `--settings`
```

---

## Model routing rules

Every `/v1/messages` and `/v1/messages/count_tokens` request is routed by its `model` field in this order:

| Model name | Routed to | Rule |
| --- | --- | --- |
| `workstation/qwen3-coder:30b` | provider `workstation`, upstream model `qwen3-coder:30b` | `prefix` |
| `claude-opus-5-5`, `gemini-4-carbon-high` | first provider whose `match` globs match | `match` |
| `qwen3:14b` | the single provider whose discovered/static catalog lists it | `discovered` |
| anything else | the provider marked `default: true`, if any | `default` |

A bare model name listed by two providers without a `match` rule returns a `404` naming both candidates so you can disambiguate with `<provider>/<model>`. Built-in aliases such as `opus`, `sonnet`, and `haiku` are expanded by Claude Code into `claude-*` IDs before they reach the gateway; marking static entries `bare: true` launches Claude Code with `--model opus` rather than `--model anthropic/opus` and leaves `/model`'s built-in rows uncluttered.

---

## Credentials and network safety

- **`auth: passthrough`** forwards the caller's `Authorization`, `x-api-key`, and `anthropic-beta` headers untouched. Use this on your `anthropic` provider so a Claude subscription login (or `ANTHROPIC_API_KEY`) works seamlessly.
- **`api_key: ...`** strips the caller's credentials and sends the provider's own key (`x-api-key` for `anthropic`, `Authorization: Bearer` for `openai`, `x-goog-api-key` for `gemini`). Use `auth: {mode: key, key: ..., header: ...}` to override which header (`x-api-key`, `authorization`, or `x-goog-api-key`) carries it.
- **`auth: none`** (the default) strips caller credentials completely. Your Anthropic login token never reaches a server unless you explicitly set `auth: passthrough` on that provider.

The gateway itself has no authentication. Keep `gateway.host: 127.0.0.1`: binding `0.0.0.0` exposes your local/tunnelled servers to anyone on your network.

---

## Providers in detail

### Ollama (local and remote)

Ollama 0.14+ speaks `/v1/messages` natively, so set `protocol: anthropic` and `models: ollama`.

- **Context window sizing:** Claude Code's system prompt and tools take tens of thousands of tokens on the first turn. Ollama sizes a model's context from the server's RAM (defaulting to `4096` below 24 GiB) unless `OLLAMA_CONTEXT_LENGTH` is set on the server (for example `OLLAMA_CONTEXT_LENGTH=65536 ollama serve`); the Anthropic Messages API cannot set Ollama's context per request. Check what a loaded model actually got with `curl http://host:11434/api/ps`.
- **Remote machines:** An entry under `tunnels:` opens a background SSH control-master session (`llmswitch status` inspects it, `llmswitch down` closes it, `llmswitch up --force` replaces a stale one). If the remote host is unreachable within `timeout` seconds (default `5`), the launcher warns and continues with your other providers. If both machines share a private network such as Tailscale, you can skip `tunnels:` and point `base_url` straight at `http://<tailnet-ip>:11434`.

### Google models

Both routes below can coexist in the same `config.yaml`:

1. **Google subscription via [antigravity-claude-proxy](https://github.com/badrisnarayanan/antigravity-claude-proxy)** (`http://127.0.0.1:8080`):
   - Set `protocol: anthropic`, `base_url: http://127.0.0.1:8080`, `models: anthropic`, and optionally `match: ["gemini-*"]`.
   - **Enable `compat.system_as_message: true`.** Google's Cloud Code backend rejects requests whose `systemInstruction` matches segments of Claude Code's system prompt with a misleading `429 RESOURCE_EXHAUSTED` (`You have exhausted your capacity on gemini-...`) even when quota is full. Moving `system` into a leading `system`-role message bypasses that check while preserving the instructions.
   - **Enable `compat.drop_empty_enum_values: true`.** The proxy converts tool schemas into Gemini's OpenAPI subset, which rejects an empty string in an `enum` (`400 ... parameters.properties[...].enum[0]: cannot be empty`). Some MCP servers use `""` as a "none" choice; this option removes it, and removes an `enum` that held nothing else. Requests whose tool schemas have no empty values are unaffected.
   - **Switching back to Claude mid-session:** `antigravity-claude-proxy` attaches `thoughtSignature` onto `tool_use` blocks and emits unsigned `thinking` blocks, both of which Anthropic's API rejects with `400 ... Extra inputs are not permitted`. Keep `drop_block_fields: {tool_use: [thoughtSignature]}` and `drop_unsigned_thinking: true` on your `anthropic` provider (pre-configured in `config.example.yaml`) so `/model` switches back to Claude cleanly.

2. **Gemini API key (`protocol: gemini`)**:
   - Speaks Google's native `generateContent` and `countTokens` endpoints rather than Gemini's OpenAI compatibility layer (which drops the thought signatures Gemini requires on multi-step tool calls).
   - **Multiple keys:** Add one provider block per key (`work-gemini`, `research-gemini`); the provider prefix distinguishes them in both the launch picker and `/model`.
   - **Thinking & tools:** Claude Code's effort level maps to Gemini's `thinkingLevel` (`low`, `medium`, `high`, with `xhigh`/`max` mapped to `high`), and models whose metadata says `thinking: false` omit thinking config automatically. Thought signatures are round-tripped inside gateway-tagged thinking blocks (`llmswitch.gemini:...`) and stripped automatically before ever reaching another provider.
   - **Media, caching, and server tools:** Images and PDFs are sent inline; Gemini's implicit prefix cache hits are reported back as `cache_read_input_tokens`; Anthropic-only server tools (such as web search) and explicit cache control markers are stripped.

### OpenAI-compatible servers (`protocol: openai`)

Translates `/v1/messages` to `/chat/completions` and back, including streaming deltas, tool calls, images, and system prompts. Anthropic-only fields (cache markers, thinking configuration, context management) are dropped; `count_tokens` returns `404` so Claude Code estimates context locally.

---

## What Claude Code sees

- Tested with Claude Code `2.1.286`–`2.1.332` (`CLAUDE_CODE_AUTO_MODE_SERVER` requires `2.1.271+`).
- `llmswitch` sets `ANTHROPIC_BASE_URL` to the gateway and passes `--model` when you pick one. Remove any `ANTHROPIC_BASE_URL` override inside `~/.claude/settings.json` `env`, which would take precedence over the launcher's environment.
- **Pass-through fidelity:** Requests to `protocol: anthropic` providers keep headers, body, and query parameters byte for byte (unless `compat` rules apply), preserving prompt caching, beta flags, rate-limit/usage headers, and error bodies. If a strict non-Anthropic upstream rejects experimental beta headers or fields, either list them in `compat` or set `CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1` in that provider's `launch.env`.
- **`/model` picker integration:** `llmswitch` passes `--settings '{"modelPicker": {"options": [...], "replaceBuiltInOptions": false}}'` so non-bare models appear alongside Claude Code's built-in Opus/Sonnet/Haiku rows. If you maintain your own `modelPicker` in `~/.claude/settings.json`, set `claude.model_picker: false`. (Claude Code's built-in `CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1` is not a replacement: it requires an API key env var rather than subscription login and filters out model IDs without `claude`.)
- **Context window & background tasks:** For unfamiliar model names, Claude Code defaults to a 200k window unless `CLAUDE_CODE_MAX_CONTEXT_TOKENS` is set (populated from `{details.context_length}` in the starter config). Background tasks such as title generation already follow the active model through a gateway.
- **Do not pin `ANTHROPIC_DEFAULT_*_MODEL` to local models:** Claude Code resolves its built-in `/model` rows and its auto-mode safety classifier through those variables. Pinning them makes Opus/Sonnet/Haiku silently route to your local model, hides the local model's own `/model` row, and sends safety checks to a model that cannot answer them.
- **Auto mode across all providers:** Claude Code sends `safeguards` on `/v1/messages` requests and expects `safeguard_results` back on `message_delta`. When an upstream returns `safeguard_results` itself (such as `api.anthropic.com`), `llmswitch` passes it through untouched. When an upstream omits `safeguard_results` (Gemini, OpenAI, Ollama, local proxies), `llmswitch` streams the turn's content blocks in real time and evaluates any `tool_use` blocks right before `message_delta` using `safeguards.model` (or the turn's own model when `safeguards.model` is unset, falling back to the turn's model if the pinned classifier fails and failing closed if neither can verify the action). Do not set `CLAUDE_CODE_AUTO_MODE_SERVER=0` in `launch.env`: that disables server-side review in Claude Code.
- **Mid-session `/model` switches:** Switching models inside a running session keeps the process environment (`launch.env`) from session start; start a fresh `llmswitch` session when changing `CLAUDE_CODE_MAX_CONTEXT_TOKENS` or similar launch-time variables matters.

---

## Automatic updates

By default (`updates: auto`), the launcher spawns a detached background check at most once every `check_hours` (default `24`) that runs `git ls-remote --tags --refs` against the package's `Repository` URL:

- **`updates: auto`**: upgrades `uv tool` or `pipx` installs in the background when a newer `v<major>.<minor>.<patch>` tag appears. The next launch prints a one-line notice and restarts the background gateway only when `active_requests == 0` in `/healthz`, so an in-flight stream in another terminal is never cut off.
- **`updates: notify`**: prints a one-line notice when a newer release tag exists without installing it.
- **`updates: off`**: disables update checks completely.
- **Local checkouts** (`uv tool install .` or `uv tool install --editable .`) are never modified automatically.
- Run `llmswitch update` (or `llmswitch update --check`) at any time to check and upgrade immediately.

---

## Gateway endpoints

| Endpoint | Purpose |
| --- | --- |
| `POST /v1/messages` | Anthropic Messages API (streaming and non-streaming) |
| `POST /v1/messages/count_tokens` | Token counting (forwarded or translated; `404` when unsupported so Claude Code estimates locally) |
| `GET /v1/models` | Anthropic-shaped model list across all providers |
| `HEAD /api/hello`, `GET /api/hello` | Lightweight liveness probe |
| `GET /healthz` | Daemon version, PID, listen URL, `active_requests`, and per-provider status |
| `GET /llmswitch/models?refresh=1` | Full catalog with provider metadata (`refresh=1` bypasses `discovery_ttl`) |
| `POST /llmswitch/refresh` | Force-refresh all provider catalogs |

---

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `port 11436 is in use by ...` | Another process holds the gateway port; `llmswitch up --force` replaces an older `llmswitch`, otherwise change `gateway.port` |
| `tunnel 'x': local port ... in use by ssh` | Leftover SSH forward from an earlier session; run `llmswitch up --force` |
| `model 'foo' is not served by any provider` | Check `llmswitch models`; specify `<provider>/<model>` if ambiguous |
| `401` on Claude models | Ensure the `anthropic` provider has `auth: passthrough` and `~/.claude/settings.json` is not overriding `ANTHROPIC_BASE_URL` or credentials |
| Local model answers are cut short or forgetful | Raise `OLLAMA_CONTEXT_LENGTH` on the Ollama server (for example `OLLAMA_CONTEXT_LENGTH=65536 ollama serve`) and verify with `curl http://host:11434/api/ps` |
| `400 ... Extra inputs are not permitted` from a non-Anthropic server | Strip the unsupported field via `compat.drop_fields` or `compat.drop_tool_fields` |
| `400 messages.N.content.M.tool_use.thoughtSignature: Extra inputs are not permitted` after switching from Gemini to Claude | Add `compat: {drop_block_fields: {tool_use: [thoughtSignature]}, drop_unsigned_thinking: true}` to your `anthropic` provider |
| `400 ... function_declarations[N].parameters.properties[...].enum[0]: cannot be empty` on a Google model | Add `compat: {drop_empty_enum_values: true}` on the `antigravity-claude-proxy` provider (see [Google models](#google-models)) |
| `RESOURCE_EXHAUSTED: You have exhausted your capacity on gemini-...` while proxy dashboard shows quota | Add `compat: {system_as_message: true}` on the `antigravity-claude-proxy` provider (see [Google models](#google-models)) |
| Request hangs and times out | Run `llmswitch logs -n 50` to inspect which upstream received the request and why it stalled |
| `... is temporarily unavailable, so auto mode cannot determine the safety of ...` | Auto-mode classifier was routed to a busy local model; remove `ANTHROPIC_DEFAULT_*_MODEL` pins from `launch.env` |
| `/model` highlights Sonnet while a local model answers, or the local model row is missing | `ANTHROPIC_DEFAULT_SONNET_MODEL` was pinned to the local model; remove the pin |

---

## Extending with custom protocols

A provider implements a wire protocol rather than a specific vendor. Subclass `llmswitch.providers.base.Provider`, set `protocol = "myproto"`, implement `discover`, `messages`, and `count_tokens`, and register an entry point under `[project.entry-points."llmswitch.providers"]` in your own package. `protocol: myproto` can then be used directly in `config.yaml`.
