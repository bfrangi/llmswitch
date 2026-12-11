from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from llmswitch.config import ConfigError, TunnelSpec, parse_config, resolve_config_path
from llmswitch.init_template import render_template


def parse(text: str, path: Path = Path("/tmp/c.yaml")):
    return parse_config(yaml.safe_load(text), path)


MINIMAL = """
providers:
  a: {protocol: anthropic, base_url: http://a.test}
"""


def test_defaults() -> None:
    cfg = parse(MINIMAL)
    assert cfg.gateway.port == 11436
    assert cfg.gateway.base_url == "http://127.0.0.1:11436"
    assert cfg.providers[0].auth.mode == "none"
    assert cfg.providers[0].models.source == "none"
    assert cfg.claude.command == "claude"
    assert cfg.safeguards.enabled is True
    assert cfg.safeguards.model is None
    assert cfg.safeguards.timeout == 15.0


def test_full_config(config) -> None:
    names = [p.name for p in config.providers]
    assert names == ["anthropic", "ollama", "strict", "openai"]
    anth = config.provider("anthropic")
    assert anth.auth.mode == "passthrough" and anth.match == ["claude-*"]
    assert anth.models.static[0].bare is True
    openai = config.provider("openai")
    assert openai.auth.mode == "key" and openai.auth.key == "sk-test"
    assert openai.base_url == "http://openai.test/v1"
    strict = config.provider("strict")
    assert strict.compat.drop_fields == ["context_management"] and strict.compat.drop_headers == ["anthropic-beta"]
    assert config.tunnels["box"].local_ports() == [11435]
    assert [t.name for t in config.tunnels_in_use()] == ["box"]
    assert config.provider("ollama").launch.env["HUB_MODEL"] == "{model}"


def test_auth_mapping_form() -> None:
    cfg = parse("""
providers:
  a: {protocol: openai, base_url: http://a.test, auth: {mode: key, key: abc, header: X-Api-Key}}
""")
    assert cfg.providers[0].auth.header == "x-api-key"


def test_gemini_provider() -> None:
    cfg = parse("""
providers:
  g:
    protocol: gemini
    base_url: https://generativelanguage.googleapis.com/v1beta
    api_key: AIza-k
    models: {source: gemini, include: ["gemini-*"]}
  vertex: {protocol: gemini, base_url: https://v.test, auth: {mode: key, key: t, header: Authorization}}
""")
    g, vertex = cfg.providers
    assert g.protocol == "gemini" and g.models.source == "gemini" and g.auth.key == "AIza-k"
    assert vertex.auth.header == "authorization"
    with pytest.raises(ConfigError, match="x-goog-api-key"):
        parse("providers:\n  a: {protocol: gemini, base_url: http://a, auth: {key: k, header: x-goog-key}}")


@pytest.mark.parametrize(
    "snippet, needle",
    [
        ("providers:\n  a: {protocol: carrier-pigeon, base_url: http://a}", "protocol"),
        ("providers:\n  a/b: {protocol: anthropic, base_url: http://a}", "provider names"),
        ("providers:\n  a: {protocol: anthropic, base_url: a.test}", "http://"),
        ("providers:\n  a: {protocol: anthropic, base_url: http://a, tunnel: nope}", "no tunnel named"),
        (
            "providers:\n  a: {protocol: anthropic, base_url: http://a, default: true}\n  b: {protocol: anthropic, base_url: http://b, default: true}",
            "only one provider",
        ),
        ("providers:\n  a: {protocol: anthropic, base_url: http://a, prefix: x}", "unknown key"),
        ("providers:\n  a: {protocol: anthropic, base_url: http://a, auth: key}", "needs a key"),
        ("providers:\n  a: {protocol: anthropic, base_url: http://a, models: {source: magic}}", "models.source"),
        ("gateway: {port: '11436'}\nproviders:\n  a: {protocol: anthropic, base_url: http://a}", "integer"),
        ("providers: {}", "at least one"),
        ("bogus: 1\nproviders:\n  a: {protocol: anthropic, base_url: http://a}", "unknown key"),
    ],
)
def test_rejects_bad_config(snippet: str, needle: str) -> None:
    with pytest.raises(ConfigError, match=needle):
        parse(snippet)


def test_env_interpolation(monkeypatch) -> None:
    monkeypatch.setenv("HUB_T_KEY", "secret")
    monkeypatch.delenv("HUB_T_MISSING", raising=False)
    cfg = parse("""
providers:
  a: {protocol: openai, base_url: "${HUB_T_URL:-http://a.test}/v1", api_key: "${HUB_T_KEY}"}
""")
    assert cfg.providers[0].auth.key == "secret"
    assert cfg.providers[0].base_url == "http://a.test/v1"
    with pytest.raises(ConfigError, match="HUB_T_MISSING"):
        parse('providers:\n  a: {protocol: openai, base_url: http://a, api_key: "${HUB_T_MISSING}"}')


def test_list_form_and_shorthands() -> None:
    cfg = parse("""
providers:
  - name: one
    protocol: anthropic
    base_url: http://one.test/
    models: [m1, {id: m2, display_name: Two}]
  - name: two
    protocol: openai
    base_url: http://two.test
    models: {source: openai, include: ["gpt-*"], exclude: ["*-mini"]}
""")
    assert cfg.providers[0].base_url == "http://one.test"
    assert [m.id for m in cfg.providers[0].models.static] == ["m1", "m2"]
    assert cfg.providers[1].models.include == ["gpt-*"]


def test_resolve_config_path(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("LLMSWITCH_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert resolve_config_path() == tmp_path / "llmswitch" / "config.yaml"
    monkeypatch.setenv("LLMSWITCH_CONFIG", str(tmp_path / "x.yaml"))
    assert resolve_config_path() == tmp_path / "x.yaml"
    assert resolve_config_path(tmp_path / "y.yaml") == tmp_path / "y.yaml"


def test_tunnel_local_ports() -> None:
    t = TunnelSpec("t", "host", ["127.0.0.1:2222:localhost:22", "3333:db:5432"])
    assert t.local_ports() == [2222, 3333]
    assert t.timeout == 5.0


def test_tunnel_timeout_parsing() -> None:
    cfg = parse("""
tunnels:
  box: {ssh: box, forward: "11435:localhost:11434", timeout: 2.5}
providers:
  a: {protocol: anthropic, base_url: http://a.test, tunnel: box}
""")
    assert cfg.tunnels["box"].timeout == 2.5


def test_antigravity_protocol_and_models() -> None:
    cfg = parse("""
providers:
  ag:
    protocol: antigravity
    base_url: http://127.0.0.1:8080/v1
    models: antigravity
""")
    assert cfg.providers[0].protocol == "antigravity"
    assert cfg.providers[0].models.source == "antigravity"


@pytest.mark.parametrize("local", ["http://127.0.0.1:11434", None])
@pytest.mark.parametrize("ag", ["http://127.0.0.1:8080", None])
def test_template_is_valid(local: str | None, ag: str | None) -> None:
    cfg = parse(render_template(local, ag))
    assert cfg.provider("anthropic").auth.mode == "passthrough"
    assert (cfg.provider("local") is not None) is bool(local)
    assert (cfg.provider("google") is not None) is bool(ag)


def test_conversation_compat_options(config) -> None:
    c = config.provider("strict").compat
    assert c.drop_block_fields == {"tool_use": ["thoughtSignature"]}
    assert c.drop_unsigned_thinking is True
    assert c.system_as_message is True
    assert c.drop_empty_enum_values is True
    assert not config.provider("anthropic").compat.drop_unsigned_thinking


def test_conversation_compat_options_are_type_checked() -> None:
    with pytest.raises(ConfigError, match="drop_unsigned_thinking"):
        parse("""
providers:
  a: {protocol: anthropic, base_url: http://a.test, compat: {drop_unsigned_thinking: "yes"}}
""")
    with pytest.raises(ConfigError, match="drop_empty_enum_values"):
        parse("""
providers:
  a: {protocol: anthropic, base_url: http://a.test, compat: {drop_empty_enum_values: 1}}
""")
    with pytest.raises(ConfigError, match=r"drop_block_fields\.tool_use"):
        parse("""
providers:
  a: {protocol: anthropic, base_url: http://a.test, compat: {drop_block_fields: {tool_use: 3}}}
""")


def test_safeguards_parsing() -> None:
    off_bool = parse("safeguards: false\n" + MINIMAL)
    assert off_bool.safeguards.enabled is False and off_bool.safeguards.model is None

    off_str = parse('safeguards: "off"\n' + MINIMAL)
    assert off_str.safeguards.enabled is False

    shorthand = parse("safeguards: gemini-key/gemini-3.8-flash\n" + MINIMAL)
    assert shorthand.safeguards.enabled is True
    assert shorthand.safeguards.model == "gemini-key/gemini-3.8-flash"

    full = parse("safeguards: {enabled: true, model: fast/m, timeout: 6.5}\n" + MINIMAL)
    assert full.safeguards.enabled is True
    assert full.safeguards.model == "fast/m"
    assert full.safeguards.timeout == 6.5

    for bad, needle in (
        ('safeguards: "   "\n' + MINIMAL, "must not be empty"),
        ("safeguards: {timeout: 0}\n" + MINIMAL, "must be positive"),
        ("safeguards: {extra: 1}\n" + MINIMAL, "unknown key"),
    ):
        with pytest.raises(ConfigError, match=needle):
            parse(bad)
