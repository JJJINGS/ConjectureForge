"""Provider catalog covering Official Account Login CLIs, US Big 3 APIs, and Chinese Model APIs."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from conjecture_forge.config import ForgeConfig


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    display_name: str
    auth_mode: str  # "cli_login" | "api_key" | "offline"
    region: str  # "US" | "CN" | "LOCAL"
    protocol: str  # "gemini_cli" | "codex_cli" | "claude_cli" | "gemini_rest" | "anthropic_rest" | "openai_compat" | "offline"
    default_deep_model: str
    default_fast_model: str
    env_vars: List[str] = field(default_factory=list)
    default_base_url: str = ""
    cli_binary: str = ""
    cli_install_cmd: str = ""
    cli_login_cmd: str = ""
    # Approximate USD per 1M tokens: (input, cached_input, output)
    deep_pricing_per_1m: tuple[float, float, float] = (0.0, 0.0, 0.0)
    fast_pricing_per_1m: tuple[float, float, float] = (0.0, 0.0, 0.0)
    notes: str = ""


PROVIDERS: Dict[str, ProviderSpec] = {
    # -------------------------------------------------------------------------
    # 1. Official Account Login Modes (Subscription Quota via Official CLIs)
    # -------------------------------------------------------------------------
    "gemini-login": ProviderSpec(
        name="gemini-login",
        display_name="Google Gemini Account Login (Gemini Pro / Ultra via official Gemini CLI)",
        auth_mode="cli_login",
        region="US",
        protocol="gemini_cli",
        default_deep_model="gemini-2.5-pro",
        default_fast_model="gemini-2.5-flash",
        cli_binary="gemini",
        cli_install_cmd="npm install -g @google/gemini-cli",
        cli_login_cmd="gemini",
        deep_pricing_per_1m=(0.0, 0.0, 0.0),
        fast_pricing_per_1m=(0.0, 0.0, 0.0),
        notes="Uses your Google AI Pro / Ultra subscription OAuth login in official `gemini` CLI (`gemini -p --output-format json`). Automatically routes routine steps to Flash to save Pro daily request quota.",
    ),
    "chatgpt-login": ProviderSpec(
        name="chatgpt-login",
        display_name="ChatGPT Account Login (Plus / Pro / Team via official OpenAI Codex CLI)",
        auth_mode="cli_login",
        region="US",
        protocol="codex_cli",
        default_deep_model="",
        default_fast_model="",
        cli_binary="codex",
        cli_install_cmd="npm install -g @openai/codex",
        cli_login_cmd="codex login",
        deep_pricing_per_1m=(0.0, 0.0, 0.0),
        fast_pricing_per_1m=(0.0, 0.0, 0.0),
        notes="Uses your ChatGPT subscription OAuth login in official `codex` CLI (`codex exec --ephemeral`).",
    ),
    "claude-login": ProviderSpec(
        name="claude-login",
        display_name="Claude Code Account Login (Pro / Max via official Claude Code CLI)",
        auth_mode="cli_login",
        region="US",
        protocol="claude_cli",
        default_deep_model="sonnet",
        default_fast_model="haiku",
        cli_binary="claude",
        cli_install_cmd="npm install -g @anthropic-ai/claude-code",
        cli_login_cmd="claude login",
        deep_pricing_per_1m=(0.0, 0.0, 0.0),
        fast_pricing_per_1m=(0.0, 0.0, 0.0),
        notes="Uses your Claude Pro / Max subscription login in official `claude` CLI (`claude -p --output-format json`).",
    ),
    # -------------------------------------------------------------------------
    # 2. US Big 3 Direct API Keys (BYOK)
    # -------------------------------------------------------------------------
    "gemini": ProviderSpec(
        name="gemini",
        display_name="Google Gemini API (Google AI Studio BYOK)",
        auth_mode="api_key",
        region="US",
        protocol="gemini_rest",
        default_deep_model="gemini-2.5-pro",
        default_fast_model="gemini-2.5-flash",
        env_vars=["GEMINI_API_KEY", "GOOGLE_API_KEY"],
        default_base_url="https://generativelanguage.googleapis.com/v1beta",
        deep_pricing_per_1m=(1.25, 0.31, 10.0),
        fast_pricing_per_1m=(0.30, 0.075, 2.50),
        notes="Supports AI Studio free tier, Google AI Pro monthly Cloud credits, and implicit context caching.",
    ),
    "openai": ProviderSpec(
        name="openai",
        display_name="OpenAI API (GPT / o-series BYOK)",
        auth_mode="api_key",
        region="US",
        protocol="openai_compat",
        default_deep_model="gpt-4.1",
        default_fast_model="gpt-4.1-mini",
        env_vars=["OPENAI_API_KEY"],
        default_base_url="https://api.openai.com/v1",
        deep_pricing_per_1m=(2.00, 0.50, 8.00),
        fast_pricing_per_1m=(0.40, 0.10, 1.60),
        notes="Supports automatic prefix caching (`cached_tokens`) and reasoning models (`o3`, `o4-mini`).",
    ),
    "anthropic": ProviderSpec(
        name="anthropic",
        display_name="Anthropic Claude API (BYOK)",
        auth_mode="api_key",
        region="US",
        protocol="anthropic_rest",
        default_deep_model="claude-sonnet-4-20250514",
        default_fast_model="claude-3-5-haiku-latest",
        env_vars=["ANTHROPIC_API_KEY"],
        default_base_url="https://api.anthropic.com/v1",
        deep_pricing_per_1m=(3.00, 0.30, 15.00),
        fast_pricing_per_1m=(0.80, 0.08, 4.00),
        notes="Automatically attaches ephemeral `cache_control` blocks on static system prompts (90% cache read discount).",
    ),
    "openrouter": ProviderSpec(
        name="openrouter",
        display_name="OpenRouter Cloud OAuth / API (1-Click Web Sign-In for GPT · Claude · Gemini · DeepSeek)",
        auth_mode="api_key",
        region="US",
        protocol="openai_compat",
        default_deep_model="google/gemini-2.5-pro",
        default_fast_model="deepseek/deepseek-chat",
        env_vars=["OPENROUTER_API_KEY"],
        default_base_url="https://openrouter.ai/api/v1",
        deep_pricing_per_1m=(1.25, 0.31, 10.00),
        fast_pricing_per_1m=(0.27, 0.07, 1.10),
        notes="Supports true 1-click browser OAuth2 PKCE login on public multi-user websites without sharing host credentials.",
    ),
    # -------------------------------------------------------------------------
    # 3. Chinese Model APIs (国模全套原生支持)
    # -------------------------------------------------------------------------
    "deepseek": ProviderSpec(
        name="deepseek",
        display_name="DeepSeek API (深度求索 — 极高性价比 + 自动硬盘前缀缓存)",
        auth_mode="api_key",
        region="CN",
        protocol="openai_compat",
        default_deep_model="deepseek-reasoner",
        default_fast_model="deepseek-chat",
        env_vars=["DEEPSEEK_API_KEY"],
        default_base_url="https://api.deepseek.com/v1",
        deep_pricing_per_1m=(0.55, 0.14, 2.19),
        fast_pricing_per_1m=(0.27, 0.07, 1.10),
        notes="Ideal L1 frugal partner for Gemini Pro! Automatic prefix cache hit drops input token price by ~75-90%.",
    ),
    "qwen": ProviderSpec(
        name="qwen",
        display_name="Qwen / DashScope API (阿里云通义千问 / QwQ)",
        auth_mode="api_key",
        region="CN",
        protocol="openai_compat",
        default_deep_model="qwen-max",
        default_fast_model="qwen-plus",
        env_vars=["DASHSCOPE_API_KEY", "QWEN_API_KEY"],
        default_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        deep_pricing_per_1m=(1.60, 0.32, 6.40),
        fast_pricing_per_1m=(0.11, 0.02, 0.28),
        notes="Alibaba Cloud DashScope OpenAI-compatible endpoint; also supports `qwq-plus`.",
    ),
    "kimi": ProviderSpec(
        name="kimi",
        display_name="Moonshot / Kimi API (月之暗面 Kimi / Kimina 生态)",
        auth_mode="api_key",
        region="CN",
        protocol="openai_compat",
        default_deep_model="kimi-k2-0711-preview",
        default_fast_model="moonshot-v1-32k",
        env_vars=["MOONSHOT_API_KEY", "KIMI_API_KEY"],
        default_base_url="https://api.moonshot.cn/v1",
        deep_pricing_per_1m=(0.60, 0.15, 2.50),
        fast_pricing_per_1m=(0.30, 0.10, 1.20),
        notes="Strong mathematical & coding capabilities via Kimi K2.",
    ),
    "zhipu": ProviderSpec(
        name="zhipu",
        display_name="Zhipu GLM API (智谱清言 GLM-4)",
        auth_mode="api_key",
        region="CN",
        protocol="openai_compat",
        default_deep_model="glm-4-plus",
        default_fast_model="glm-4-flash",
        env_vars=["ZHIPU_API_KEY", "GLM_API_KEY"],
        default_base_url="https://open.bigmodel.cn/api/paas/v4",
        deep_pricing_per_1m=(0.70, 0.18, 0.70),
        fast_pricing_per_1m=(0.01, 0.005, 0.01),
        notes="`glm-4-flash` offers ultra-low/free-tier cost for high-frequency L1 tactic iterations.",
    ),
    "siliconflow": ProviderSpec(
        name="siliconflow",
        display_name="SiliconFlow API (硅基流动 — 开源推理与 Prover 模型聚合)",
        auth_mode="api_key",
        region="CN",
        protocol="openai_compat",
        default_deep_model="deepseek-ai/DeepSeek-R1",
        default_fast_model="Qwen/Qwen2.5-Coder-32B-Instruct",
        env_vars=["SILICONFLOW_API_KEY"],
        default_base_url="https://api.siliconflow.cn/v1",
        deep_pricing_per_1m=(0.55, 0.55, 2.19),
        fast_pricing_per_1m=(0.18, 0.18, 0.18),
        notes="Great serverless host for open-weights math & coder models.",
    ),
    "doubao": ProviderSpec(
        name="doubao",
        display_name="Volcengine Doubao Ark API (字节火山方舟 / Seed 生态)",
        auth_mode="api_key",
        region="CN",
        protocol="openai_compat",
        default_deep_model="doubao-1-5-thinking-pro-250415",
        default_fast_model="doubao-1-5-pro-32k-250115",
        env_vars=["ARK_API_KEY", "DOUBAO_API_KEY"],
        default_base_url="https://ark.cn-beijing.volces.com/api/v3",
        deep_pricing_per_1m=(0.55, 0.11, 2.20),
        fast_pricing_per_1m=(0.11, 0.02, 0.28),
        notes="Pass your Ark model or endpoint ID (`ep-...`) via `--deep-model` / `--fast-model`.",
    ),
    # -------------------------------------------------------------------------
    # 4. Custom / Local Self-Hosted Provers (Goedel-Prover-V2/V3, DeepSeek-Prover-V2, Ollama, vLLM)
    # -------------------------------------------------------------------------
    "custom": ProviderSpec(
        name="custom",
        display_name="Custom OpenAI-Compatible Endpoint (vLLM / Ollama / Goedel-Prover / DeepSeek-Prover)",
        auth_mode="api_key",
        region="LOCAL",
        protocol="openai_compat",
        default_deep_model="Goedel-LM/Goedel-Prover-V2-32B",
        default_fast_model="Goedel-LM/Goedel-Prover-V2-8B",
        env_vars=["CUSTOM_API_KEY"],
        default_base_url="http://127.0.0.1:8000/v1",
        deep_pricing_per_1m=(0.0, 0.0, 0.0),
        fast_pricing_per_1m=(0.0, 0.0, 0.0),
        notes="Connect local vLLM, SGLang, Ollama, or Featherless endpoints hosting open-weight Lean 4 provers.",
    ),
    "offline": ProviderSpec(
        name="offline",
        display_name="Offline Symbolic Mode (Zero-API: Pure CAS + Lean 4 L0 Tactics)",
        auth_mode="offline",
        region="LOCAL",
        protocol="offline",
        default_deep_model="symbolic-engine",
        default_fast_model="symbolic-engine",
        notes="Runs pure CAS counterexample search, certificate synthesis, and Lean 4 zero-cost tactic sweeps with 0 external calls.",
    ),
}


PROVIDER_ALIASES: Dict[str, str] = {
    "gemini-cli": "gemini-login",
    "gemini_pro": "gemini-login",
    "gemini-pro": "gemini-login",
    "google-login": "gemini-login",
    "chatgpt": "chatgpt-login",
    "codex": "chatgpt-login",
    "codex-cli": "chatgpt-login",
    "claude-code": "claude-login",
    "claude-cli": "claude-login",
    "claude": "anthropic",
    "dashscope": "qwen",
    "moonshot": "kimi",
    "glm": "zhipu",
    "ark": "doubao",
}


def resolve_provider_name(name: str) -> str:
    key = name.strip().lower()
    return PROVIDER_ALIASES.get(key, key)


def resolve_api_key(spec: ProviderSpec, cfg: ForgeConfig) -> Optional[str]:
    # In isolated multi-tenant Web mode, NEVER leak server environment variables!
    if cfg.isolated_tenant_mode:
        stored = cfg.api_keys.get(spec.name, "").strip()
        return stored or None

    for env_var in spec.env_vars:
        val = os.environ.get(env_var, "").strip()
        if val:
            return val
    stored = cfg.api_keys.get(spec.name, "").strip()
    if stored:
        return stored
    if spec.name == "custom":
        # Local vLLM/Ollama frequently accept dummy keys
        if spec.name in cfg.base_urls or os.environ.get("CUSTOM_API_BASE"):
            return "EMPTY"
    return None


def resolve_base_url(spec: ProviderSpec, cfg: ForgeConfig) -> str:
    if not cfg.isolated_tenant_mode and spec.name == "custom" and os.environ.get("CUSTOM_API_BASE"):
        return os.environ["CUSTOM_API_BASE"].rstrip("/")
    if spec.name in cfg.base_urls and cfg.base_urls[spec.name].strip():
        return cfg.base_urls[spec.name].strip().rstrip("/")
    return spec.default_base_url.rstrip("/")


def find_cli_binary(spec: ProviderSpec, cfg: ForgeConfig) -> Optional[str]:
    if not spec.cli_binary:
        return None
    if spec.name in cfg.cli_paths and Path(cfg.cli_paths[spec.name]).exists():
        return cfg.cli_paths[spec.name]
    found = shutil.which(spec.cli_binary)
    if found:
        return found
    # Check common user-local npm / node / bin locations
    extra_dirs = [
        Path.home() / ".local" / "node" / "bin",
        Path.home() / ".npm-global" / "bin",
        Path.home() / ".local" / "bin",
        Path.home() / "bin",
    ]
    nvm_dir = Path.home() / ".nvm" / "versions" / "node"
    if nvm_dir.exists():
        for vdir in sorted(nvm_dir.iterdir(), reverse=True):
            extra_dirs.append(vdir / "bin")
    for d in extra_dirs:
        cand = d / spec.cli_binary
        if cand.exists() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def is_cli_authenticated(spec: ProviderSpec, cfg: ForgeConfig) -> bool:
    """Checks whether the active user/tenant sandbox actually holds valid OAuth credentials for `spec`."""
    home = Path(cfg.tenant_home) if (cfg.isolated_tenant_mode and cfg.tenant_home) else Path.home()
    if spec.protocol == "gemini_cli":
        gdir = home / ".gemini"
        return any((gdir / f).exists() and (gdir / f).stat().st_size > 10 for f in ("oauth_creds.json", "google_accounts.json"))
    if spec.protocol == "codex_cli":
        af = home / ".codex" / "auth.json"
        return af.exists() and af.stat().st_size > 10
    if spec.protocol == "claude_cli":
        candidates = [
            home / ".claude" / ".credentials.json",
            home / ".claude.json",
        ]
        for c in candidates:
            if c.exists() and c.stat().st_size > 20:
                txt = c.read_text(encoding="utf-8", errors="ignore")
                if "oauthAccount" in txt or "accessToken" in txt or "claudeAiOauth" in txt:
                    return True
        return False
    return False


def check_cli_auth_hint(spec: ProviderSpec, cfg: ForgeConfig) -> tuple[bool, str]:
    """Non-intrusive check whether an official login CLI appears installed & has session state in the active home."""
    binary = find_cli_binary(spec, cfg)
    if not binary:
        return False, f"`{spec.cli_binary}` CLI not installed (`{spec.cli_install_cmd}`)"

    if is_cli_authenticated(spec, cfg):
        return True, "Authorized in private sandbox"
    return True, "Ready for 1-click web sign-in"
