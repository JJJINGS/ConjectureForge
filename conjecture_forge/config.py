"""Configuration & persistent credential management for ConjectureForge."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional


DEFAULT_HOME = Path(os.environ.get("CFORGE_HOME", "~/.conjecture_forge")).expanduser()


@dataclass
class BudgetPolicy:
    """Strict per-problem quota, cost, and wall-clock time guardrails."""

    max_requests: int = 8
    max_tokens: int = 64000
    max_cost_usd: float = 0.50
    max_time_sec: int = 180
    enable_prompt_cache: bool = True
    enable_response_cache: bool = True
    fuse_stage1_and_cas: bool = True


@dataclass
class ForgeConfig:
    """Global & workspace configuration for ConjectureForge."""

    # Two-tier frugal routing:
    # - `deep` handles conjecture decomposition, hard proof sketches, and re-planning.
    # - `fast` handles CAS script generation and localized Lean tactic hole repair.
    deep_provider: str = "auto"
    deep_model: str = ""
    fast_provider: str = "auto"
    fast_model: str = ""

    # Stored API keys (kept chmod 600 in ~/.conjecture_forge/config.json)
    api_keys: Dict[str, str] = field(default_factory=dict)

    # Optional base URL overrides (for proxies, SiliconFlow, Doubao Ark, local vLLM/Goedel-Prover)
    base_urls: Dict[str, str] = field(default_factory=dict)

    # Optional explicit binary paths for official login CLIs (gemini, codex, claude)
    cli_paths: Dict[str, str] = field(default_factory=dict)

    # Execution & exploration settings
    cas_default_bound: int = 2000
    cas_timeout_sec: int = 15
    lean_timeout_sec: int = 30
    bounded_certificate_n: int = 40
    budget: BudgetPolicy = field(default_factory=BudgetPolicy)

    # Multi-tenant security isolation flags (transient, never persisted to global config)
    isolated_tenant_mode: bool = False
    tenant_user_id: str = ""
    tenant_home: str = ""

    @classmethod
    def config_path(cls) -> Path:
        DEFAULT_HOME.mkdir(parents=True, exist_ok=True)
        return DEFAULT_HOME / "config.json"

    @classmethod
    def db_path(cls) -> Path:
        DEFAULT_HOME.mkdir(parents=True, exist_ok=True)
        return DEFAULT_HOME / "forge_state.sqlite3"

    @classmethod
    def load(cls, workspace_dir: Optional[Path] = None) -> "ForgeConfig":
        cfg = cls()
        paths = [cls.config_path()]
        if workspace_dir:
            local_cfg = workspace_dir / ".conjecture_forge.json"
            if local_cfg.exists():
                paths.append(local_cfg)

        for p in paths:
            if p.exists():
                try:
                    raw = json.loads(p.read_text(encoding="utf-8"))
                    cfg._merge_dict(raw)
                except Exception:
                    pass

        # Load `.env` in current or workspace dir if present
        env_candidates = [Path.cwd() / ".env"]
        if workspace_dir:
            env_candidates.append(workspace_dir / ".env")
        for env_file in env_candidates:
            if env_file.exists():
                cfg._load_dotenv(env_file)

        return cfg

    def _merge_dict(self, raw: Dict[str, Any]) -> None:
        for k in (
            "deep_provider",
            "deep_model",
            "fast_provider",
            "fast_model",
            "cas_default_bound",
            "cas_timeout_sec",
            "lean_timeout_sec",
            "bounded_certificate_n",
        ):
            if k in raw and raw[k] is not None:
                setattr(self, k, raw[k])
        for dict_key in ("api_keys", "base_urls", "cli_paths"):
            if isinstance(raw.get(dict_key), dict):
                getattr(self, dict_key).update(raw[dict_key])
        if isinstance(raw.get("budget"), dict):
            b = raw["budget"]
            for bk in (
                "max_requests",
                "max_tokens",
                "max_cost_usd",
                "max_time_sec",
                "enable_prompt_cache",
                "enable_response_cache",
                "fuse_stage1_and_cas",
            ):
                if bk in b and b[bk] is not None:
                    setattr(self.budget, bk, b[bk])

    def _load_dotenv(self, env_path: Path) -> None:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v

    def save(self) -> Path:
        path = self.config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        for transient_key in ("isolated_tenant_mode", "tenant_user_id", "tenant_home"):
            data.pop(transient_key, None)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        return path
