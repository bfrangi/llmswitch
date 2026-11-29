"""Render ``docs/picker.png`` by driving the real ``llmswitch`` TUI in a PTY and ``xterm.js``.

Starts an in-process gateway backed by mocked provider discovery endpoints, launches
``python -m llmswitch`` attached to a pseudo-terminal so ``ncurses`` draws the real picker,
sends real keystrokes, and feeds the captured ANSI byte stream into ``@xterm/xterm`` inside
headless Chrome at 2x device scale.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import fcntl
import hashlib
import json
import os
import pty
import select
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import zlib
from pathlib import Path
from typing import Any

import httpx
import uvicorn

from llmswitch.config import load_config
from llmswitch.daemon import GatewayManager
from llmswitch.gateway import create_app

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = ROOT / "docs" / "picker.png"
XTERM_VERSION = "5.5.0"
COLS = 88
ROWS = 25
UI_DIGEST_KEY = b"llmswitch-ui"

VISUAL_SPEC = {
    "cols": COLS,
    "rows": ROWS,
    "fontFamily": '"DejaVu Sans Mono", monospace',
    "fontSize": 14,
    "lineHeight": 1.15,
    "frame": {"background": "#212121", "padding": "14px 16px", "borderRadius": "8px", "border": "1px solid #3a3a3a"},
    "theme": {
        "background": "#212121",
        "foreground": "#f2f2f2",
        "cursor": "#f2f2f2",
        "cursorAccent": "#212121",
        "black": "#171421",
        "red": "#dc322f",
        "green": "#33d17a",
        "yellow": "#a76a36",
        "blue": "#1962bd",
        "magenta": "#a347ba",
        "cyan": "#2aa1b3",
        "white": "#d0cfcc",
        "brightBlack": "#5e5c64",
        "brightRed": "#f66151",
        "brightGreen": "#43ff98",
        "brightYellow": "#e9ad0c",
        "brightBlue": "#2f85ee",
        "brightMagenta": "#c061cb",
        "brightCyan": "#33c7de",
        "brightWhite": "#ffffff",
    },
}


# ------------------------------------------------------------ mocked upstreams

LOCAL_OLLAMA = {
    "models": [
        {
            "name": "qwen3:14b",
            "size": 9_300_000_000,
            "capabilities": ["tools", "thinking"],
            "details": {"parameter_size": "14.8B", "family": "qwen3", "context_length": 40960},
        },
        {
            "name": "gemma4:27b",
            "size": 17_000_000_000,
            "capabilities": ["tools", "vision"],
            "details": {"parameter_size": "27.2B", "family": "gemma4", "context_length": 131072},
        },
    ]
}

WORKSTATION_OLLAMA = {
    "models": [
        {
            "name": "qwen3-coder:30b",
            "size": 19_000_000_000,
            "capabilities": ["tools"],
            "details": {"parameter_size": "30.5B", "family": "qwen3moe", "context_length": 262144},
        },
        {
            "name": "deepseek-r1:70b",
            "size": 42_000_000_000,
            "capabilities": ["thinking"],
            "details": {"parameter_size": "70.6B", "family": "llama", "context_length": 131072},
        },
    ]
}

GOOGLE_PROXY_MODELS = {
    "object": "list",
    "data": [
        {"id": "gemini-4-carbon-high", "display_name": "Gemini 4 Carbon (High)"},
        {"id": "gemini-3.8-flash-high", "display_name": "Gemini 3.8 Flash (High)"},
        {"id": "claude-opus-5-5-high", "display_name": "Claude Opus 5.5 (High)"},
    ],
}

GEMINI_API_MODELS = {
    "models": [
        {
            "name": "models/gemini-4-argon",
            "displayName": "Gemini 4 Argon",
            "inputTokenLimit": 1_048_576,
            "outputTokenLimit": 65_536,
            "thinking": True,
            "supportedGenerationMethods": ["generateContent"],
        },
        {
            "name": "models/gemini-3.8-flash",
            "displayName": "Gemini 3.8 Flash",
            "inputTokenLimit": 1_048_576,
            "outputTokenLimit": 65_536,
            "thinking": True,
            "supportedGenerationMethods": ["generateContent"],
        },
    ]
}


def _mock_upstream(request: httpx.Request) -> httpx.Response:
    key = (request.url.scheme, request.url.host, request.url.port, request.url.path)
    if key == ("http", "127.0.0.1", 11434, "/api/tags"):
        return httpx.Response(200, json=LOCAL_OLLAMA)
    if key == ("http", "127.0.0.1", 11435, "/api/tags"):
        return httpx.Response(200, json=WORKSTATION_OLLAMA)
    if key == ("http", "127.0.0.1", 8080, "/v1/models"):
        return httpx.Response(200, json=GOOGLE_PROXY_MODELS)
    if key == ("https", "generativelanguage.googleapis.com", None, "/v1beta/models"):
        return httpx.Response(200, json=GEMINI_API_MODELS)
    return httpx.Response(404, json={"error": f"unmocked {request.url}"})


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _write_demo_config(tmp: Path, port: int) -> Path:
    cfg = tmp / "config.yaml"
    cfg.write_text(
        f"""\
gateway:
  host: 127.0.0.1
  port: {port}
  state_dir: {tmp / "state"}

providers:
  anthropic:
    protocol: anthropic
    base_url: https://api.anthropic.com
    auth: passthrough
    match: ["claude-*"]
    models:
      - {{id: default, bare: true, description: "whatever Claude Code would pick on its own"}}
      - {{id: opus, bare: true, description: "alias resolved by Claude Code"}}
      - {{id: sonnet, bare: true, description: "alias resolved by Claude Code"}}
      - {{id: haiku, bare: true, description: "alias resolved by Claude Code"}}

  local:
    protocol: anthropic
    base_url: http://127.0.0.1:11434
    models: ollama

  workstation:
    protocol: anthropic
    base_url: http://127.0.0.1:11435
    models: ollama

  google:
    protocol: anthropic
    base_url: http://127.0.0.1:8080
    models: anthropic
    match: ["gemini-*"]

  gemini-key:
    protocol: gemini
    base_url: https://generativelanguage.googleapis.com/v1beta
    api_key: demo
    models:
      source: gemini
      include: ["gemini-*"]

updates: off

claude:
  command: "true"
"""
    )
    return cfg


# --------------------------------------------------------------- PTY capture


def _drain_until(fd: int, buf: bytearray, *, needle: bytes, quiet: float = 0.08, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        wait = quiet if needle in buf else 0.05
        ready, _, _ = select.select([fd], [], [], wait)
        if not ready:
            if needle in buf:
                return
            continue
        try:
            chunk = os.read(fd, 65536)
        except OSError:
            break
        if not chunk:
            break
        buf.extend(chunk)
    if needle in buf:
        return
    raise TimeoutError(f"timed out waiting for {needle!r}; output so far:\n{buf.decode('utf-8', 'replace')}")


def capture_pty_ansi() -> bytes:
    """Run ``python -m llmswitch`` in a real PTY and return the raw ANSI stream before exit."""
    with tempfile.TemporaryDirectory(prefix="llmswitch-shot-") as raw_tmp:
        tmp = Path(raw_tmp)
        port = _free_port()
        cfg_path = _write_demo_config(tmp, port)
        config = load_config(cfg_path)

        server_holder: list[uvicorn.Server] = []

        def serve() -> None:
            async def run() -> None:
                async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_upstream)) as client:
                    app = create_app(config, http=client)
                    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
                    server_holder.append(srv)
                    await srv.serve()

            asyncio.run(run())

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        gm = GatewayManager(config)
        deadline = time.monotonic() + 10.0
        while not gm.is_up():
            if time.monotonic() > deadline:
                raise TimeoutError("demo gateway did not start")
            time.sleep(0.02)

        master_fd, slave_fd = pty.openpty()
        fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
        env = {
            **os.environ,
            "TERM": "xterm-256color",
            "COLORTERM": "truecolor",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "PYTHONPATH": str(ROOT),
        }
        env.pop("NO_COLOR", None)

        proc = subprocess.Popen(
            [sys.executable, "-m", "llmswitch.cli", "--config", str(cfg_path)],
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            env=env,
            start_new_session=True,
            close_fds=True,
        )
        os.close(slave_fd)

        buf = bytearray()
        try:
            _drain_until(master_fd, buf, needle=b"choose a model for Claude Code")
            # Move selection down to workstation/qwen3-coder:30b (xterm application-cursor Down: ESC O B).
            for _ in range(7):
                os.write(master_fd, b"\x1bOB")
                time.sleep(0.02)
            _drain_until(master_fd, buf, needle=b"workstation/qwen3-coder:30", quiet=0.1)
            captured = bytes(buf)
            os.write(master_fd, b"\x1b")
            proc.wait(timeout=5)
        finally:
            if proc.poll() is None:
                proc.kill()
            os.close(master_fd)
            if server_holder:
                server_holder[0].should_exit = True
            thread.join(timeout=5)

        # Keep only from alternate-screen entry onward so pre-TUI lines never flash.
        alt = captured.find(b"\x1b[?1049h")
        return captured[alt:] if alt >= 0 else captured


# ------------------------------------------------------- xterm.js + Chrome CDP

NODE_CDP_SCRIPT = r"""
import { spawn } from 'node:child_process';
import { readFileSync, writeFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const [chromeBin, htmlPath, outPng] = process.argv.slice(2);
const chrome = spawn(
  chromeBin,
  [
    '--headless=new',
    '--no-sandbox',
    '--disable-gpu',
    '--disable-dev-shm-usage',
    '--hide-scrollbars',
    '--force-color-profile=srgb',
    '--font-render-hinting=none',
    '--remote-debugging-pipe',
  ],
  { stdio: ['ignore', 'ignore', 'pipe', 'pipe', 'pipe'] },
);

let stderr = '';
chrome.stderr.on('data', (d) => { stderr += d.toString(); });

const toChrome = chrome.stdio[3];
const fromChrome = chrome.stdio[4];

let nextId = 1;
const pending = new Map();
const waiters = [];
let rxBuf = Buffer.alloc(0);

fromChrome.on('data', (chunk) => {
  rxBuf = Buffer.concat([rxBuf, chunk]);
  let nul;
  while ((nul = rxBuf.indexOf(0)) !== -1) {
    const raw = rxBuf.subarray(0, nul).toString('utf8');
    rxBuf = rxBuf.subarray(nul + 1);
    if (!raw) continue;
    const msg = JSON.parse(raw);
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(JSON.stringify(msg.error)));
      else resolve(msg.result);
    } else if (msg.method) {
      for (let i = waiters.length - 1; i >= 0; i--) {
        if (waiters[i].method === msg.method && (!waiters[i].sessionId || waiters[i].sessionId === msg.sessionId)) {
          const w = waiters.splice(i, 1)[0];
          w.resolve(msg.params);
        }
      }
    }
  }
});

function send(method, params = {}, sessionId = undefined) {
  const id = nextId++;
  const payload = sessionId ? { id, method, params, sessionId } : { id, method, params };
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    toChrome.write(JSON.stringify(payload) + '\0');
  });
}

try {
  const { targetInfos } = await send('Target.getTargets');
  const page = targetInfos.find((t) => t.type === 'page') || (await send('Target.createTarget', { url: 'about:blank' }));
  const targetId = page.targetId;
  const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true });

  await send('Page.enable', {}, sessionId);
  await send('Emulation.setFocusEmulationEnabled', { enabled: true }, sessionId);
  await send('Emulation.setDeviceMetricsOverride', {
    width: 1200,
    height: 900,
    deviceScaleFactor: 2,
    mobile: false,
  }, sessionId);
  await send('Emulation.setDefaultBackgroundColorOverride', {
    color: { r: 0, g: 0, b: 0, a: 0 },
  }, sessionId);

  const targetUrl = pathToFileURL(htmlPath).href;
  await send('Page.navigate', { url: targetUrl }, sessionId);

  let rect = null;
  const deadline = Date.now() + 10000;
  while (!rect && Date.now() < deadline) {
    try {
      const evalRes = await send('Runtime.evaluate', {
        expression: `location.href === ${JSON.stringify(targetUrl)} && window.__renderDone ? window.__renderDone : null`,
        awaitPromise: true,
        returnByValue: true,
      }, sessionId);
      if (evalRes.exceptionDetails) {
        throw new Error('Page error: ' + JSON.stringify(evalRes.exceptionDetails));
      }
      if (evalRes.result && evalRes.result.value) {
        rect = evalRes.result.value;
        break;
      }
    } catch (e) {
      if (!String(e).includes('Inspected target navigated or closed') && !String(e).includes('Execution context was destroyed')) {
        throw e;
      }
    }
    await new Promise((r) => setTimeout(r, 20));
  }
  if (!rect) throw new Error('Timed out waiting for __renderDone');
  const shot = await send('Page.captureScreenshot', {
    format: 'png',
    clip: { x: rect.x, y: rect.y, width: rect.width, height: rect.height, scale: 1 },
  }, sessionId);

  writeFileSync(outPng, Buffer.from(shot.data, 'base64'));
  await send('Browser.close');
} catch (err) {
  chrome.kill('SIGKILL');
  console.error(stderr);
  throw err;
}
"""


def _ensure_xterm() -> tuple[Path, Path]:
    cache = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")) / "llmswitch-screenshot"
    xterm = cache / "node_modules" / "@xterm" / "xterm"
    headless = cache / "node_modules" / "@xterm" / "headless"
    if not (xterm / "lib" / "xterm.js").exists() or not (headless / "lib-headless" / "xterm-headless.js").exists():
        cache.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "npm",
                "install",
                "--silent",
                "--no-audit",
                "--no-fund",
                "--prefix",
                str(cache),
                f"@xterm/xterm@{XTERM_VERSION}",
                f"@xterm/headless@{XTERM_VERSION}",
            ],
            check=True,
        )
    return xterm, headless


def _compute_ui_digest(headless_dir: Path, ansi: bytes) -> str:
    """Hash the parsed 88x25 terminal cell/attribute/cursor grid plus VISUAL_SPEC."""
    probe = r"""
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
const [entry, cols, rowsCount] = process.argv.slice(1);
const { Terminal } = require(entry);
const ansi = readFileSync(0);
const term = new Terminal({ cols: Number(cols), rows: Number(rowsCount), scrollback: 0, allowProposedApi: true });
await new Promise((resolve) => term.write(ansi, resolve));
const buf = term.buffer.active;
const rows = [];
for (let y = 0; y < term.rows; y++) {
  const line = buf.getLine(y);
  const cells = [];
  for (let x = 0; x < term.cols; x++) {
    const c = line.getCell(x);
    cells.push([
      c.getChars() || ' ',
      c.getFgColorMode(),
      c.getFgColor(),
      c.getBgColorMode(),
      c.getBgColor(),
      c.isBold(),
      c.isDim(),
      c.isUnderline(),
      c.isInverse(),
    ]);
  }
  rows.push(cells);
}
process.stdout.write(JSON.stringify({ cursorX: buf.cursorX, cursorY: buf.cursorY, rows }));
"""
    entry = str(headless_dir / "lib-headless" / "xterm-headless.js")
    out = subprocess.run(
        ["node", "--input-type=module", "-e", probe, "--", entry, str(COLS), str(ROWS)],
        input=ansi,
        capture_output=True,
        check=True,
    )
    payload = json.dumps(
        {"spec": VISUAL_SPEC, "grid": json.loads(out.stdout.decode("utf-8"))},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _find_chrome() -> str:
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError("neither google-chrome nor chromium was found on PATH")


def _build_html(xterm_dir: Path, ansi: bytes) -> str:
    b64 = base64.b64encode(ansi).decode("ascii")
    css = (xterm_dir / "css" / "xterm.css").read_text(encoding="utf-8")
    js = (xterm_dir / "lib" / "xterm.js").read_text(encoding="utf-8").replace("</script>", "<\\/script>")
    frame = VISUAL_SPEC["frame"]
    theme_json = json.dumps(VISUAL_SPEC["theme"])
    font_family = json.dumps(VISUAL_SPEC["fontFamily"])
    return f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<style>{css}</style>
<script>{js}</script>
<style>
  html, body {{
    margin: 0;
    padding: 24px;
    background: transparent;
  }}
  #frame {{
    display: inline-block;
    background: {frame["background"]};
    padding: {frame["padding"]};
    border-radius: {frame["borderRadius"]};
    border: {frame["border"]};
    box-sizing: border-box;
  }}
  .xterm .xterm-viewport {{
    overflow: hidden !important;
    background-color: {frame["background"]} !important;
  }}
  .xterm-viewport::-webkit-scrollbar {{
    display: none;
  }}
</style>
</head>
<body>
  <div id="frame"><div id="term"></div></div>
  <script>
    window.__renderDone = (async () => {{
      await document.fonts.ready;
      const term = new Terminal({{
        cols: {COLS},
        rows: {ROWS},
        scrollback: 0,
        fontFamily: {font_family},
        fontSize: {VISUAL_SPEC["fontSize"]},
        lineHeight: {VISUAL_SPEC["lineHeight"]},
        customGlyphs: true,
        drawBoldTextInBrightColors: true,
        cursorBlink: false,
        cursorStyle: 'block',
        theme: {theme_json},
      }});
      const host = document.getElementById('term');
      term.open(host);
      term.focus();

      const bytes = Uint8Array.from(atob('{b64}'), (c) => c.charCodeAt(0));
      await new Promise((resolve) => term.write(bytes, resolve));

      // Trim any scrollbar gutter xterm reserves beside .xterm-screen.
      const screen = host.querySelector('.xterm-screen');
      host.style.width = screen.style.width;
      host.style.height = screen.style.height;

      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      const r = document.getElementById('frame').getBoundingClientRect();
      return {{
        x: Math.round(r.x),
        y: Math.round(r.y),
        width: Math.round(r.width),
        height: Math.round(r.height),
      }};
    }})();
  </script>
</body>
</html>
"""


def _read_ui_digest(path: Path) -> str | None:
    if not path.exists():
        return None
    raw = path.read_bytes()
    sig = b"\x89PNG\r\n\x1a\n"
    if not raw.startswith(sig):
        return None
    pos = len(sig)
    prefix = UI_DIGEST_KEY + b"\x00"
    while pos + 12 <= len(raw):
        (length,) = struct.unpack(">I", raw[pos : pos + 4])
        ctype = raw[pos + 4 : pos + 8]
        data = raw[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"tEXt" and data.startswith(prefix):
            return data[len(prefix) :].decode("ascii", "ignore")
    return None


def _canonical_png(raw: bytes, ui_digest: str) -> bytes:
    """Keep only critical PNG chunks + UI digest tEXt chunk, max-compressing IDAT."""
    sig = b"\x89PNG\r\n\x1a\n"
    if not raw.startswith(sig):
        raise ValueError("not a PNG image")
    chunks: list[tuple[bytes, bytes]] = []
    idat = bytearray()
    pos = len(sig)
    while pos < len(raw):
        (length,) = struct.unpack(">I", raw[pos : pos + 4])
        ctype = raw[pos + 4 : pos + 8]
        data = raw[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IDAT":
            idat.extend(data)
        elif ctype in (b"IHDR", b"PLTE", b"tRNS", b"IEND"):
            chunks.append((ctype, data))

    def pack_chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    compressed = zlib.compress(zlib.decompress(bytes(idat)), level=9)
    text_data = UI_DIGEST_KEY + b"\x00" + ui_digest.encode("ascii")
    out = bytearray(sig)
    for ctype, data in chunks:
        if ctype == b"IEND":
            out.extend(pack_chunk(b"tEXt", text_data))
            out.extend(pack_chunk(b"IDAT", compressed))
        out.extend(pack_chunk(ctype, data))
    return bytes(out)


def render_png(ansi: bytes, output: Path, *, force: bool = False) -> bool:
    xterm_dir, headless_dir = _ensure_xterm()
    ui_digest = _compute_ui_digest(headless_dir, ansi)
    if not force and _read_ui_digest(output) == ui_digest:
        return False
    chrome = _find_chrome()
    with tempfile.TemporaryDirectory(prefix="llmswitch-cdp-") as raw_tmp:
        tmp = Path(raw_tmp)
        html_path = tmp / "index.html"
        script_path = tmp / "capture.mjs"
        raw_png = tmp / "raw.png"
        html_path.write_text(_build_html(xterm_dir, ansi))
        script_path.write_text(NODE_CDP_SCRIPT)
        subprocess.run(["node", str(script_path), chrome, str(html_path), str(raw_png)], check=True)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(_canonical_png(raw_png.read_bytes(), ui_digest))
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-o", "--output", type=Path, default=DEFAULT_OUTPUT, help="destination PNG path")
    ap.add_argument(
        "--force", action="store_true", help="re-render even when the terminal grid and theme are unchanged"
    )
    args: Any = ap.parse_args(argv)
    ansi = capture_pty_ansi()
    if render_png(ansi, args.output, force=args.force):
        print(f"wrote {args.output} ({args.output.stat().st_size} bytes)")
    else:
        print(f"unchanged {args.output} (UI digest matches)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
