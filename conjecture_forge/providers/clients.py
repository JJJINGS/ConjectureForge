"""Unified LLM execution adapters for Direct APIs and Official Account-Login CLIs."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

from conjecture_forge.config import ForgeConfig
from conjecture_forge.providers.registry import (
    ProviderSpec,
    find_cli_binary,
    resolve_api_key,
    resolve_base_url,
)
from conjecture_forge.security import redact_secrets

try:
    import requests as _requests
except ImportError:
    _requests = None


ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


class ProviderInvocationError(RuntimeError):
    """Raised when an API call or official CLI invocation fails."""


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    tier: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    from_cache: bool = False
    reasoning_text: str = ""
    raw_meta: Dict[str, Any] = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, int(len(text) / 3.4))


def compute_cost_usd(
    pricing_per_1m: tuple[float, float, float],
    prompt_tokens: int,
    cached_tokens: int,
    completion_tokens: int,
) -> float:
    in_price, cache_price, out_price = pricing_per_1m
    uncached_in = max(0, prompt_tokens - cached_tokens)
    return (
        (uncached_in / 1_000_000.0) * in_price
        + (cached_tokens / 1_000_000.0) * cache_price
        + (completion_tokens / 1_000_000.0) * out_price
    )


def _augmented_path() -> str:
    base_path = os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")
    extras = [
        str(Path.home() / ".local" / "node" / "bin"),
        str(Path.home() / ".npm-global" / "bin"),
        str(Path.home() / ".local" / "bin"),
    ]
    parts = base_path.split(":")
    for e in reversed(extras):
        if e not in parts and os.path.isdir(e):
            parts.insert(0, e)
    return ":".join(parts)


def _build_cli_subprocess_env(cfg: ForgeConfig) -> Dict[str, str]:
    """Builds a clean subprocess environment for official CLIs, enforcing per-tenant HOME isolation in Web mode."""
    aug_path = _augmented_path()
    if not cfg.isolated_tenant_mode:
        env = os.environ.copy()
        env["PATH"] = aug_path
        return env
    # Strip all host secrets; bind HOME strictly to the authenticated user's 0700 tenant directory!
    safe_env = {
        "PATH": aug_path,
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "NO_COLOR": "1",
    }
    if cfg.tenant_home:
        safe_env["HOME"] = cfg.tenant_home
        safe_env["XDG_CONFIG_HOME"] = str(os.path.join(cfg.tenant_home, ".config"))
    return safe_env


def _http_post_json(url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: int = 120) -> Dict[str, Any]:
    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = {"Content-Type": "application/json", **headers}
    safe_url = redact_secrets(url)
    if _requests is not None:
        resp = _requests.post(url, headers=req_headers, data=body_bytes, timeout=timeout)
        if resp.status_code >= 400:
            raise ProviderInvocationError(
                f"HTTP {resp.status_code} from {safe_url}: {redact_secrets(resp.text[:600])}"
            )
        return resp.json()

    req = urllib.request.Request(url, data=body_bytes, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = redact_secrets(e.read().decode("utf-8", errors="replace")[:600])
        raise ProviderInvocationError(f"HTTP {e.code} from {safe_url}: {err_body}") from e


def _extract_json_object(raw: str) -> Optional[Dict[str, Any]]:
    cleaned = ANSI_ESCAPE_RE.sub("", raw).strip()
    if not cleaned:
        return None
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    # Official CLIs occasionally print update notices before the JSON envelope
    first_brace = cleaned.find("{")
    last_brace = cleaned.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        snippet = cleaned[first_brace : last_brace + 1]
        try:
            obj = json.loads(snippet)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    return None


def invoke_provider(
    spec: ProviderSpec,
    cfg: ForgeConfig,
    model: str,
    tier: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.2,
    max_output_tokens: int = 4096,
    timeout_sec: int = 180,
) -> LLMResponse:
    """Dispatches a single stateless, prefix-cache-friendly call to the chosen provider."""
    pricing = spec.deep_pricing_per_1m if tier == "deep" else spec.fast_pricing_per_1m
    t0 = time.monotonic()

    if spec.protocol == "gemini_rest":
        resp = _invoke_gemini_rest(
            spec, cfg, model, tier, system_prompt, user_prompt, temperature, max_output_tokens, pricing, timeout_sec
        )
    elif spec.protocol == "anthropic_rest":
        resp = _invoke_anthropic_rest(
            spec, cfg, model, tier, system_prompt, user_prompt, temperature, max_output_tokens, pricing, timeout_sec
        )
    elif spec.protocol == "openai_compat":
        resp = _invoke_openai_compat(
            spec, cfg, model, tier, system_prompt, user_prompt, temperature, max_output_tokens, pricing, timeout_sec
        )
    elif spec.protocol == "gemini_cli":
        resp = _invoke_gemini_cli(spec, cfg, model, tier, system_prompt, user_prompt, timeout_sec)
    elif spec.protocol == "codex_cli":
        resp = _invoke_codex_cli(spec, cfg, model, tier, system_prompt, user_prompt, timeout_sec)
    elif spec.protocol == "claude_cli":
        resp = _invoke_claude_cli(spec, cfg, model, tier, system_prompt, user_prompt, timeout_sec)
    elif spec.protocol == "offline":
        raise ProviderInvocationError(
            "Offline symbolic mode does not make external LLM calls; use CAS + L0 tactics or configure an account/API key."
        )
    else:
        raise ProviderInvocationError(f"Unsupported provider protocol: {spec.protocol}")

    resp.latency_ms = int((time.monotonic() - t0) * 1000)
    return resp


def _refresh_google_oauth_if_needed(bundle: Dict[str, Any]) -> str:
    access_token = str(bundle.get("access_token") or "")
    expires_at = float(bundle.get("expires_at") or 0.0)
    refresh_token = str(bundle.get("refresh_token") or "")
    client_id = str(bundle.get("client_id") or "")
    client_secret = str(bundle.get("client_secret") or "")
    if access_token and (not expires_at or time.time() < expires_at - 60):
        return access_token
    if not (refresh_token and client_id and client_secret):
        return access_token
    form_bytes = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=form_bytes,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read().decode("utf-8"))
    new_tok = str(data.get("access_token") or access_token)
    bundle["access_token"] = new_tok
    if data.get("expires_in"):
        bundle["expires_at"] = time.time() + float(data["expires_in"])
    return new_tok


def _invoke_gemini_rest(
    spec: ProviderSpec,
    cfg: ForgeConfig,
    model: str,
    tier: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_output_tokens: int,
    pricing: tuple[float, float, float],
    timeout_sec: int,
) -> LLMResponse:
    api_key = resolve_api_key(spec, cfg)
    if not api_key:
        raise ProviderInvocationError(
            "Missing Gemini credential. Sign in with Google OAuth, use `gemini-login`, or set a Gemini API key."
        )
    base = resolve_base_url(spec, cfg)
    headers: Dict[str, str] = {}

    # Support both standard AI Studio API Keys (`AIza...`) AND Google OAuth 2.0 Bearer tokens (`ya29...` / JSON bundle)
    if api_key.startswith("{") and '"google_oauth"' in api_key:
        bundle = json.loads(api_key)
        bearer = _refresh_google_oauth_if_needed(bundle)
        url = f"{base}/models/{model}:generateContent"
        headers["Authorization"] = f"Bearer {bearer}"
    elif api_key.startswith("ya29.") or api_key.startswith("oauth_bearer:"):
        bearer = api_key.split("oauth_bearer:", 1)[-1].strip()
        url = f"{base}/models/{model}:generateContent"
        headers["Authorization"] = f"Bearer {bearer}"
    else:
        url = f"{base}/models/{model}:generateContent?key={api_key}"

    payload: Dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_output_tokens,
        },
    }
    if system_prompt:
        payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}

    data = _http_post_json(url, headers=headers, payload=payload, timeout=timeout_sec)
    candidates = data.get("candidates") or []
    if not candidates:
        raise ProviderInvocationError(f"Gemini API returned no candidates: {json.dumps(data)[:400]}")

    parts = (candidates[0].get("content") or {}).get("parts") or []
    texts = []
    thoughts = []
    for p in parts:
        if p.get("thought"):
            thoughts.append(p.get("text", ""))
        elif "text" in p:
            texts.append(p["text"])
    text = "\n".join(texts).strip()

    usage = data.get("usageMetadata") or {}
    prompt_toks = int(usage.get("promptTokenCount") or estimate_tokens(system_prompt + user_prompt))
    comp_toks = int(
        (usage.get("candidatesTokenCount") or 0)
        + (usage.get("thoughtsTokenCount") or 0)
        or estimate_tokens(text)
    )
    cached_toks = int(usage.get("cachedContentTokenCount") or 0)
    cost = compute_cost_usd(pricing, prompt_toks, cached_toks, comp_toks)

    return LLMResponse(
        text=text,
        provider=spec.name,
        model=model,
        tier=tier,
        prompt_tokens=prompt_toks,
        completion_tokens=comp_toks,
        cached_tokens=cached_toks,
        cost_usd=cost,
        reasoning_text="\n".join(thoughts).strip(),
        raw_meta={"usageMetadata": usage},
    )


def _invoke_anthropic_rest(
    spec: ProviderSpec,
    cfg: ForgeConfig,
    model: str,
    tier: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_output_tokens: int,
    pricing: tuple[float, float, float],
    timeout_sec: int,
) -> LLMResponse:
    api_key = resolve_api_key(spec, cfg)
    if not api_key:
        raise ProviderInvocationError(
            "Missing Anthropic API key. Set `ANTHROPIC_API_KEY`, run `cforge auth set-key anthropic <KEY>`, "
            "or use `--provider claude-login` to use your Claude Code account login."
        )
    base = resolve_base_url(spec, cfg)
    url = f"{base}/messages"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    payload: Dict[str, Any] = {
        "model": model,
        "max_tokens": max_output_tokens,
        "temperature": temperature,
        "messages": [{"role": "user", "content": user_prompt}],
    }
    if system_prompt:
        block: Dict[str, Any] = {"type": "text", "text": system_prompt}
        if cfg.budget.enable_prompt_cache:
            block["cache_control"] = {"type": "ephemeral"}
        payload["system"] = [block]

    data = _http_post_json(url, headers=headers, payload=payload, timeout=timeout_sec)
    blocks = data.get("content") or []
    texts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
    thinking = [b.get("thinking", "") for b in blocks if b.get("type") == "thinking"]
    text = "\n".join(texts).strip()

    usage = data.get("usage") or {}
    cache_read = int(usage.get("cache_read_input_tokens") or 0)
    cache_create = int(usage.get("cache_creation_input_tokens") or 0)
    raw_in = int(usage.get("input_tokens") or 0)
    prompt_toks = raw_in + cache_read + cache_create
    comp_toks = int(usage.get("output_tokens") or estimate_tokens(text))
    cost = compute_cost_usd(pricing, prompt_toks, cache_read, comp_toks)

    return LLMResponse(
        text=text,
        provider=spec.name,
        model=model,
        tier=tier,
        prompt_tokens=prompt_toks,
        completion_tokens=comp_toks,
        cached_tokens=cache_read,
        cost_usd=cost,
        reasoning_text="\n".join(thinking).strip(),
        raw_meta={"usage": usage},
    )


def _invoke_openai_compat(
    spec: ProviderSpec,
    cfg: ForgeConfig,
    model: str,
    tier: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_output_tokens: int,
    pricing: tuple[float, float, float],
    timeout_sec: int,
) -> LLMResponse:
    api_key = resolve_api_key(spec, cfg)
    if not api_key:
        env_hint = " / ".join(spec.env_vars) if spec.env_vars else "API key"
        raise ProviderInvocationError(
            f"Missing API key for `{spec.name}` ({spec.display_name}). "
            f"Set `{env_hint}` or run `cforge auth set-key {spec.name} <KEY>`."
        )
    base = resolve_base_url(spec, cfg)
    url = f"{base}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"}

    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_prompt})

    payload: Dict[str, Any] = {
        "model": model,
        "messages": messages,
    }
    # Reasoning models like o3 / o4-mini / deepseek-reasoner disallow or ignore custom temperature
    is_reasoning_model = any(
        tag in model.lower() for tag in ("reasoner", "o1", "o3", "o4", "qwq", "deepseek-r1")
    )
    if is_reasoning_model:
        if spec.name == "openai":
            payload["max_completion_tokens"] = max_output_tokens
        else:
            payload["max_tokens"] = max_output_tokens
    else:
        payload["temperature"] = temperature
        payload["max_tokens"] = max_output_tokens

    data = _http_post_json(url, headers=headers, payload=payload, timeout=timeout_sec)
    choices = data.get("choices") or []
    if not choices:
        raise ProviderInvocationError(f"{spec.name} returned no choices: {json.dumps(data)[:400]}")

    msg = choices[0].get("message") or {}
    text = (msg.get("content") or "").strip()
    reasoning = (msg.get("reasoning_content") or "").strip()

    usage = data.get("usage") or {}
    prompt_toks = int(usage.get("prompt_tokens") or estimate_tokens(system_prompt + user_prompt))
    comp_toks = int(usage.get("completion_tokens") or estimate_tokens(text))
    cached_toks = int(
        usage.get("prompt_cache_hit_tokens")
        or (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
        or 0
    )
    cost = compute_cost_usd(pricing, prompt_toks, cached_toks, comp_toks)

    return LLMResponse(
        text=text,
        provider=spec.name,
        model=model,
        tier=tier,
        prompt_tokens=prompt_toks,
        completion_tokens=comp_toks,
        cached_tokens=cached_toks,
        cost_usd=cost,
        reasoning_text=reasoning,
        raw_meta={"usage": usage},
    )


def _invoke_gemini_cli(
    spec: ProviderSpec,
    cfg: ForgeConfig,
    model: str,
    tier: str,
    system_prompt: str,
    user_prompt: str,
    timeout_sec: int,
) -> LLMResponse:
    """Official Google Gemini CLI headless mode (`gemini -p ... --output-format json`)."""
    binary = find_cli_binary(spec, cfg)
    if not binary:
        raise ProviderInvocationError(
            "Official Google Gemini CLI (`gemini`) is not installed.\n"
            f"Install it with: `{spec.cli_install_cmd}`\n"
            "Then run `gemini` once to sign in with your Google AI Pro account, or run `cforge integrate`."
        )

    combined_stdin = f"{system_prompt}\n\n---\n\n{user_prompt}".strip() if system_prompt else user_prompt
    cmd = [
        binary,
        "-p",
        "Follow the instructions and mathematical context piped via stdin. Output ONLY the requested format without invoking filesystem edits.",
        "--output-format",
        "json",
    ]
    if model:
        cmd.extend(["-m", model])

    proc = subprocess.run(
        cmd,
        input=combined_stdin,
        env=_build_cli_subprocess_env(cfg),
        capture_output=True,
        text=True,
        timeout=timeout_sec,
    )
    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or "").strip()[:600]
        raise ProviderInvocationError(
            f"Gemini CLI exited with code {proc.returncode}: {err_msg}\n"
            "Ensure you have signed in to your Gemini Pro account by running `gemini` interactively once."
        )

    parsed = _extract_json_object(proc.stdout)
    if parsed:
        if parsed.get("error"):
            raise ProviderInvocationError(f"Gemini CLI error: {parsed['error']}")
        text = str(parsed.get("response") or parsed.get("result") or "").strip()
        stats = parsed.get("stats") or {}
        tok_usage = stats.get("tokenUsage") or {}
        # Support both flat `stats.tokenUsage` and per-model `stats.models` schemas across Gemini CLI releases
        prompt_toks = int(tok_usage.get("promptTokens") or 0)
        comp_toks = int(tok_usage.get("candidatesTokens") or 0)
        cached_toks = int(tok_usage.get("cachedTokens") or 0)
        if not prompt_toks and isinstance(stats.get("models"), dict):
            for mstat in stats["models"].values():
                mt = (mstat or {}).get("tokens") or {}
                prompt_toks += int(mt.get("prompt") or 0)
                comp_toks += int(mt.get("candidates") or 0)
                cached_toks += int(mt.get("cached") or 0)
        if not prompt_toks:
            prompt_toks = estimate_tokens(combined_stdin)
        if not comp_toks:
            comp_toks = estimate_tokens(text)
        return LLMResponse(
            text=text,
            provider=spec.name,
            model=model or spec.default_deep_model,
            tier=tier,
            prompt_tokens=prompt_toks,
            completion_tokens=comp_toks,
            cached_tokens=cached_toks,
            cost_usd=0.0,  # Covered by user's Google AI Pro / Ultra subscription quota
            raw_meta={"stats": stats, "auth": "google_oauth_subscription"},
        )

    # Fallback if user's CLI version emitted plain text
    clean_text = ANSI_ESCAPE_RE.sub("", proc.stdout).strip()
    return LLMResponse(
        text=clean_text,
        provider=spec.name,
        model=model or spec.default_deep_model,
        tier=tier,
        prompt_tokens=estimate_tokens(combined_stdin),
        completion_tokens=estimate_tokens(clean_text),
        cost_usd=0.0,
        raw_meta={"auth": "google_oauth_subscription"},
    )


def _invoke_codex_cli(
    spec: ProviderSpec,
    cfg: ForgeConfig,
    model: str,
    tier: str,
    system_prompt: str,
    user_prompt: str,
    timeout_sec: int,
) -> LLMResponse:
    """Official OpenAI Codex CLI headless mode (`codex exec --ephemeral --skip-git-repo-check`)."""
    binary = find_cli_binary(spec, cfg)
    if not binary:
        raise ProviderInvocationError(
            "Official OpenAI Codex CLI (`codex`) is not installed.\n"
            f"Install it with: `{spec.cli_install_cmd}` and sign in with `codex login`."
        )

    combined_stdin = f"{system_prompt}\n\n---\n\n{user_prompt}".strip() if system_prompt else user_prompt
    with tempfile.NamedTemporaryFile("w+", suffix=".txt", delete=False) as tf:
        out_path = tf.name

    try:
        cmd = [
            binary,
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "-o",
            out_path,
        ]
        if model:
            cmd.extend(["-m", model])
        cmd.append("-")

        proc = subprocess.run(
            cmd,
            input=combined_stdin,
            env=_build_cli_subprocess_env(cfg),
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
        if proc.returncode != 0:
            err_msg = (proc.stderr or proc.stdout or "").strip()[:600]
            raise ProviderInvocationError(
                f"Codex CLI exited with code {proc.returncode}: {err_msg}\n"
                "Ensure you have signed in to ChatGPT via `codex login`."
            )
        text = ""
        if os.path.exists(out_path):
            with open(out_path, "r", encoding="utf-8") as rf:
                text = rf.read().strip()
        if not text:
            text = ANSI_ESCAPE_RE.sub("", proc.stdout).strip()
    finally:
        if os.path.exists(out_path):
            try:
                os.remove(out_path)
            except OSError:
                pass

    return LLMResponse(
        text=text,
        provider=spec.name,
        model=model or "chatgpt-codex-default",
        tier=tier,
        prompt_tokens=estimate_tokens(combined_stdin),
        completion_tokens=estimate_tokens(text),
        cost_usd=0.0,
        raw_meta={"auth": "chatgpt_subscription"},
    )


def _invoke_claude_cli(
    spec: ProviderSpec,
    cfg: ForgeConfig,
    model: str,
    tier: str,
    system_prompt: str,
    user_prompt: str,
    timeout_sec: int,
) -> LLMResponse:
    """Official Anthropic Claude Code CLI headless mode (`claude -p --output-format json`)."""
    binary = find_cli_binary(spec, cfg)
    if not binary:
        raise ProviderInvocationError(
            "Official Claude Code CLI (`claude`) is not installed.\n"
            f"Install it with: `{spec.cli_install_cmd}` and sign in with `claude login`."
        )

    combined_stdin = f"{system_prompt}\n\n---\n\n{user_prompt}".strip() if system_prompt else user_prompt
    cmd = [
        binary,
        "-p",
        "Follow the instructions piped via stdin and return only the requested answer without running tools.",
        "--output-format",
        "json",
        "--permission-mode",
        "dontAsk",
    ]
    if model:
        cmd.extend(["--model", model])

    proc = subprocess.run(
        cmd,
        input=combined_stdin,
        env=_build_cli_subprocess_env(cfg),
        capture_output=True,
        text=True,
        timeout=timeout_sec,
    )
    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or "").strip()[:600]
        raise ProviderInvocationError(
            f"Claude Code CLI exited with code {proc.returncode}: {err_msg}\n"
            "Ensure you have signed in via `claude login`."
        )

    parsed = _extract_json_object(proc.stdout)
    if parsed:
        if parsed.get("is_error"):
            raise ProviderInvocationError(f"Claude Code CLI error: {parsed.get('result')}")
        text = str(parsed.get("result") or "").strip()
        usage = parsed.get("usage") or {}
        prompt_toks = int(
            (usage.get("input_tokens") or 0)
            + (usage.get("cache_read_input_tokens") or 0)
            + (usage.get("cache_creation_input_tokens") or 0)
        ) or estimate_tokens(combined_stdin)
        comp_toks = int(usage.get("output_tokens") or estimate_tokens(text))
        cached_toks = int(usage.get("cache_read_input_tokens") or 0)
        return LLMResponse(
            text=text,
            provider=spec.name,
            model=model or spec.default_deep_model,
            tier=tier,
            prompt_tokens=prompt_toks,
            completion_tokens=comp_toks,
            cached_tokens=cached_toks,
            cost_usd=0.0,
            raw_meta={"session_id": parsed.get("session_id"), "auth": "claude_subscription"},
        )

    clean_text = ANSI_ESCAPE_RE.sub("", proc.stdout).strip()
    return LLMResponse(
        text=clean_text,
        provider=spec.name,
        model=model or spec.default_deep_model,
        tier=tier,
        prompt_tokens=estimate_tokens(combined_stdin),
        completion_tokens=estimate_tokens(clean_text),
        cost_usd=0.0,
        raw_meta={"auth": "claude_subscription"},
    )
