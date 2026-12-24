"""Zero-Trust Multi-Tenant Web Studio Server for ConjectureForge.

Security guarantees:
- Multi-user authentication (`PBKDF2-HMAC-SHA256` 310k iterations) + isolated Private Guest sandboxes.
- `HttpOnly; SameSite=Strict` hashed session cookies + mandatory `X-CSRF-Token` validation on state-changing requests.
- Zero-Knowledge Password-Derived `AES-256-GCM` personal key vault (even a raw SQLite DB dump cannot decrypt another
  user's API keys without their plaintext password); memory-only ephemeral keys scrubbed immediately after each job.
- Strict per-tenant isolation (`owner_user_id` + `0700` per-user `HOME` directory): no user can EVER view or use
  another user's API keys, CLI logins, SSE streams, run records, reports, or Lean files, nor the host server's env keys.
- OpenRouter OAuth2 PKCE 1-click web login exchange (`POST /api/oauth/openrouter/exchange`) for public web visitors.
- Strict HTTP hardening headers (`CSP`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`).
"""

from __future__ import annotations

import copy
import hmac
import http.cookies
import json
import os
import re
import secrets
import select
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from conjecture_forge import __version__
from conjecture_forge.benchmarks.zw_sun import list_benchmarks
from conjecture_forge.config import BudgetPolicy, ForgeConfig
from conjecture_forge.core.pipeline import ConjecturePipeline, PipelineOutcome
from conjecture_forge.core.store import ProofStore
from conjecture_forge.lean.workspace import LeanWorkspace
from conjecture_forge.providers.clients import _augmented_path, _http_post_json
from conjecture_forge.providers.registry import (
    PROVIDERS,
    check_cli_auth_hint,
    find_cli_binary,
    is_cli_authenticated,
    resolve_provider_name,
)
from conjecture_forge.security import (
    ActiveSession,
    LoginRateLimiter,
    SessionVaultRegistry,
    get_tenant_home,
    mask_api_key,
    redact_secrets,
)

try:
    import fcntl as _fcntl
    import pty as _pty
    import struct as _struct
    import termios as _termios
except ImportError:
    _pty = None
    _fcntl = None
    _struct = None
    _termios = None


OSC8_RE = re.compile(r"\x1B\]8;;[^\x07\x1B]*(?:\x07|\x1B\\)")
ANSI_RE = re.compile(r"\x1B(?:\[\?[0-9;]*[a-zA-Z]|\[<[a-zA-Z]|[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
URL_RE = re.compile(r"https://[^\s\"'<>\\\x00-\x1f]+")
DEVICE_CODE_RE = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4,5}\b")
SESSION_COOKIE_NAME = "cforge_session"


@dataclass
class SolveJob:
    job_id: str
    owner_user_id: str
    target: str
    status: str = "running"  # "running" | "completed" | "error"
    created_at: float = field(default_factory=time.time)
    started_monotonic: float = field(default_factory=time.monotonic)
    events: List[Dict[str, Any]] = field(default_factory=list)
    outcome: Optional[Dict[str, Any]] = None
    error: str = ""
    cancel_event: threading.Event = field(default_factory=threading.Event)
    cond: threading.Condition = field(default_factory=threading.Condition)

    def push_event(self, stage: str, message: str) -> None:
        with self.cond:
            self.events.append(
                {
                    "index": len(self.events),
                    "stage": stage,
                    "message": redact_secrets(message),
                    "elapsed_sec": round(time.monotonic() - self.started_monotonic, 2),
                }
            )
            self.cond.notify_all()

    def finish(self, outcome: PipelineOutcome) -> None:
        with self.cond:
            self.outcome = outcome.to_dict()
            self.status = "completed"
            self.cond.notify_all()

    def fail(self, err_msg: str) -> None:
        with self.cond:
            self.error = redact_secrets(err_msg)
            self.status = "error"
            self.cond.notify_all()


@dataclass
class CLILoginSession:
    session_id: str
    owner_user_id: str
    service: str
    provider_id: str
    tenant_home: Path
    status: str = "running"  # "running" | "succeeded" | "failed"
    auth_url: str = ""
    device_code: str = ""
    completion_mode: str = "code_paste"  # "code_paste" | "loopback_url_or_auto"
    expected_callback_port: int = 0
    expected_callback_path: str = ""
    created_monotonic: float = field(default_factory=time.monotonic)
    output_lines: List[str] = field(default_factory=list)
    _partial_line: str = ""
    proc: Optional[subprocess.Popen] = None
    master_fd: Optional[int] = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def append_output(self, chunk: str) -> None:
        no_osc = OSC8_RE.sub(" ", chunk)
        clean = ANSI_RE.sub("", no_osc).replace("\r\n", "\n").replace("\r", "\n")
        with self.lock:
            combined = self._partial_line + clean
            parts = combined.split("\n")
            self._partial_line = parts.pop()  # Hold trailing incomplete line until newline arrives
            lines_to_scan = list(parts)
            # Also inspect `_partial_line` for prompts without trailing newline (e.g. "Enter code: ")
            for line in lines_to_scan:
                s = line.strip()
                if not s:
                    continue
                self.output_lines.append(redact_secrets(s))
                for m_url in URL_RE.finditer(s):
                    cand_url = m_url.group(0).rstrip(".,)")
                    if any(
                        host in cand_url
                        for host in ("accounts.google.com", "auth.openai.com", "claude.ai/oauth", "anthropic.com")
                    ):
                        self.auth_url = cand_url
                        self._extract_redirect_info(cand_url)
                        break
                    if not self.auth_url:
                        self.auth_url = cand_url
                        self._extract_redirect_info(cand_url)
                if not self.device_code:
                    m_code = DEVICE_CODE_RE.search(s)
                    if m_code:
                        self.device_code = m_code.group(0)
            if len(self.output_lines) > 80:
                self.output_lines = self.output_lines[-80:]

    def _extract_redirect_info(self, url: str) -> None:
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            redir = (qs.get("redirect_uri") or [""])[0]
            if redir:
                rp = urllib.parse.urlparse(redir)
                if rp.hostname in ("localhost", "127.0.0.1") and rp.port:
                    self.expected_callback_port = int(rp.port)
                    self.expected_callback_path = rp.path or "/"
                    self.completion_mode = "loopback_url_or_auto"
        except Exception:
            pass

    def terminate(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except OSError:
                pass

    def to_dict(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "session_id": self.session_id,
                "service": self.service,
                "provider_id": self.provider_id,
                "status": self.status,
                "auth_url": self.auth_url,
                "device_code": self.device_code,
                "completion_mode": self.completion_mode,
                "expected_callback_port": self.expected_callback_port,
                "output": "\n".join(self.output_lines[-20:]),
            }


class ConjectureForgeWebApp:
    """Multi-tenant, zero-leak application controller for ConjectureForge Web Studio."""

    def __init__(self, project_dir: Optional[Path] = None, db_path: Optional[Path] = None) -> None:
        self.project_dir = (project_dir or Path(__file__).resolve().parents[2]).resolve()
        self.static_dir = Path(__file__).resolve().parent / "static"
        self.store = ProofStore(db_path=db_path)
        self.sessions = SessionVaultRegistry()
        self.rate_limiter = LoginRateLimiter(max_failures=10, window_sec=300)
        self.jobs: Dict[str, SolveJob] = {}
        self.login_sessions: Dict[str, CLILoginSession] = {}
        self._lock = threading.Lock()

    # -----------------------------------------------------------------------
    # Authentication & Isolated Session Lifecycle
    # -----------------------------------------------------------------------

    def register_and_login(self, username: str, password: str) -> Tuple[str, ActiveSession]:
        user_info, vault_key = self.store.register_user(username, password)
        get_tenant_home(user_info["user_id"])
        return self.sessions.create_session(
            user_id=user_info["user_id"],
            username=user_info["username"],
            vault_key=vault_key,
            is_guest=False,
        )

    def login_existing(self, username: str, password: str, client_ip: str) -> Tuple[str, ActiveSession]:
        if not self.rate_limiter.is_allowed(client_ip):
            raise PermissionError("Too many failed login attempts. Please wait 5 minutes.")
        auth_res = self.store.authenticate_user(username, password)
        if auth_res is None:
            self.rate_limiter.record_failure(client_ip)
            raise ValueError("Invalid username or password.")
        self.rate_limiter.clear(client_ip)
        user_info, vault_key = auth_res
        get_tenant_home(user_info["user_id"])
        return self.sessions.create_session(
            user_id=user_info["user_id"],
            username=user_info["username"],
            vault_key=vault_key,
            is_guest=False,
        )

    def create_ephemeral_guest(self) -> Tuple[str, ActiveSession]:
        guest_uid = f"guest_{uuid.uuid4().hex[:14]}"
        guest_name = f"guest-{guest_uid[-6:]}"
        ephemeral_vault_key = secrets.token_bytes(32)
        get_tenant_home(guest_uid)
        return self.sessions.create_session(
            user_id=guest_uid,
            username=guest_name,
            vault_key=ephemeral_vault_key,
            is_guest=True,
        )

    def logout_session(self, raw_cookie: str) -> None:
        sess = self.sessions.destroy_session(raw_cookie)
        if sess and sess.is_guest:
            # Ephemeral guest sandbox self-destructs 100% on sign-out!
            self._cancel_all_jobs_for_user(sess.user_id)
            self.store.wipe_all_user_data(sess.user_id, delete_account=True)

    def wipe_user_workspace(self, sess: ActiveSession) -> None:
        self._cancel_all_jobs_for_user(sess.user_id)
        sess.ephemeral_keys.clear()
        self.store.wipe_all_user_data(sess.user_id, delete_account=False)
        get_tenant_home(sess.user_id)

    def _cancel_all_jobs_for_user(self, user_id: str) -> None:
        with self._lock:
            user_jobs = [j for j in self.jobs.values() if j.owner_user_id == user_id]
        for j in user_jobs:
            j.cancel_event.set()
        with self._lock:
            for jid in [k for k, v in self.jobs.items() if v.owner_user_id == user_id]:
                self.jobs.pop(jid, None)

    # -----------------------------------------------------------------------
    # Tenant-Scoped Workspace Bootstrap & Vault Operations
    # -----------------------------------------------------------------------

    def _make_isolated_base_config(self, sess: ActiveSession) -> ForgeConfig:
        t_home = str(get_tenant_home(sess.user_id))
        return ForgeConfig(
            isolated_tenant_mode=True,
            tenant_user_id=sess.user_id,
            tenant_home=t_home,
        )

    def get_bootstrap_payload(self, sess: ActiveSession) -> Dict[str, Any]:
        tenant_cfg = self._make_isolated_base_config(sess)
        ws = LeanWorkspace(self.project_dir / "lean_workspace")
        vault_masks = self.store.list_vault_masks(sess.user_id)

        try:
            import sympy

            sympy_ver = sympy.__version__
        except ImportError:
            sympy_ver = ""

        providers_list = []
        for name, spec in PROVIDERS.items():
            cli_ok, cli_hint = (False, "")
            cli_authed = False
            has_key = False
            key_mask = ""
            base_url = spec.default_base_url

            if spec.auth_mode == "cli_login":
                cli_ok, cli_hint = check_cli_auth_hint(spec, tenant_cfg)
                cli_authed = is_cli_authenticated(spec, tenant_cfg)
            elif spec.auth_mode == "api_key":
                if name in vault_masks:
                    has_key = True
                    key_mask = vault_masks[name]["mask"]
                    if vault_masks[name]["base_url"]:
                        base_url = vault_masks[name]["base_url"]
                elif name in sess.ephemeral_keys:
                    has_key = True
                    key_mask = mask_api_key(sess.ephemeral_keys[name])

            providers_list.append(
                {
                    "id": name,
                    "display_name": spec.display_name,
                    "auth_mode": spec.auth_mode,
                    "region": spec.region,
                    "default_deep_model": spec.default_deep_model,
                    "default_fast_model": spec.default_fast_model,
                    "default_base_url": base_url,
                    "env_vars": spec.env_vars,
                    "has_saved_key": has_key,
                    "key_mask": key_mask,
                    "cli_installed": cli_ok,
                    "cli_authenticated": cli_authed,
                    "cli_hint": cli_hint,
                    "cli_install_cmd": spec.cli_install_cmd,
                    "cli_login_cmd": spec.cli_login_cmd,
                    "notes": spec.notes,
                }
            )

        benchmarks_list = [
            {
                "id": b.id,
                "title": b.title,
                "category": b.category,
                "literature_status": b.literature_status,
                "citation": b.citation,
                "statement": b.statement,
            }
            for b in list_benchmarks()
        ]

        return {
            "version": __version__,
            "user": {
                "user_id": sess.user_id,
                "username": sess.username,
                "is_guest": sess.is_guest,
            },
            "csrf_token": sess.csrf_token,
            "health": {
                "lean_available": ws.is_available(),
                "lean_version": ws.get_version() if ws.is_available() else "Not installed",
                "sympy_version": sympy_ver,
            },
            "defaults": {
                "max_cost_usd": tenant_cfg.budget.max_cost_usd,
                "max_time_sec": tenant_cfg.budget.max_time_sec,
                "max_requests": tenant_cfg.budget.max_requests,
                "cas_bound": tenant_cfg.cas_default_bound,
                "bounded_cert_n": tenant_cfg.bounded_certificate_n,
            },
            "providers": providers_list,
            "benchmarks": benchmarks_list,
            "ledger": self.store.get_global_ledger_summary(owner_user_id=sess.user_id),
        }

    def save_user_key(self, sess: ActiveSession, body: Dict[str, Any]) -> Dict[str, Any]:
        prov = resolve_provider_name(str(body.get("provider") or ""))
        key = str(body.get("api_key") or "").strip()
        base_url = str(body.get("base_url") or "").strip()
        persist = bool(body.get("persist_to_vault", True)) and not sess.is_guest

        if prov not in PROVIDERS or PROVIDERS[prov].auth_mode != "api_key":
            raise ValueError(f"Invalid API-key provider `{prov}`")
        if not key:
            raise ValueError("API key cannot be empty")

        if persist:
            masked = self.store.save_vault_secret(sess.user_id, sess.vault_key, prov, key, base_url=base_url)
            storage_mode = "aes_256_gcm_vault"
        else:
            sess.ephemeral_keys[prov] = key
            masked = mask_api_key(key)
            storage_mode = "ram_session_only"

        return {"saved": True, "provider": prov, "mask": masked, "storage_mode": storage_mode}

    def delete_user_key(self, sess: ActiveSession, provider: str) -> Dict[str, Any]:
        prov = resolve_provider_name(provider)
        sess.ephemeral_keys.pop(prov, None)
        self.store.delete_vault_secret(sess.user_id, prov)
        return {"deleted": True, "provider": prov}

    def exchange_openrouter_pkce(self, sess: ActiveSession, body: Dict[str, Any]) -> Dict[str, Any]:
        """Official OpenRouter OAuth2 PKCE code exchange into this user's isolated vault/RAM."""
        code = str(body.get("code") or "").strip()
        verifier = str(body.get("code_verifier") or "").strip()
        persist = bool(body.get("persist_to_vault", False)) and not sess.is_guest
        if not code or not verifier:
            raise ValueError("Missing OAuth `code` or `code_verifier`.")

        resp = _http_post_json(
            "https://openrouter.ai/api/v1/auth/keys",
            headers={"Accept": "application/json"},
            payload={
                "code": code,
                "code_verifier": verifier,
                "code_challenge_method": "S256",
            },
            timeout=20,
        )
        api_key = str(resp.get("key") or "").strip()
        if not api_key:
            raise ValueError("OpenRouter OAuth exchange did not return a key.")

        if persist:
            masked = self.store.save_vault_secret(sess.user_id, sess.vault_key, "openrouter", api_key)
        else:
            sess.ephemeral_keys["openrouter"] = api_key
            masked = mask_api_key(api_key)

        return {"connected": True, "provider": "openrouter", "mask": masked}

    # -----------------------------------------------------------------------
    # Tenant-Isolated Solve Execution & Per-Tenant CLI Sandbox Login
    # -----------------------------------------------------------------------

    def start_solve_job(self, sess: ActiveSession, body: Dict[str, Any]) -> SolveJob:
        target = str(body.get("target") or "").strip()
        if not target:
            raise ValueError("Conjecture / problem input (`target`) cannot be empty.")

        run_cfg = self._make_isolated_base_config(sess)
        # Load ONLY this user's own encrypted vault keys + RAM session keys (NEVER host env!)
        vault_keys, vault_urls = self.store.load_decrypted_vault(sess.user_id, sess.vault_key)
        run_cfg.api_keys.update(vault_keys)
        run_cfg.api_keys.update(sess.ephemeral_keys)
        run_cfg.base_urls.update(vault_urls)

        provider = resolve_provider_name(str(body.get("provider") or "offline"))
        if provider != "auto" and provider not in PROVIDERS:
            raise ValueError(f"Unknown provider: {provider}")

        deep_model = str(body.get("deep_model") or "").strip()
        fast_provider_raw = str(body.get("fast_provider") or "").strip()
        fast_provider = resolve_provider_name(fast_provider_raw) if fast_provider_raw else provider
        fast_model = str(body.get("fast_model") or "").strip()
        api_key = str(body.get("api_key") or "").strip()
        fast_api_key = str(body.get("fast_api_key") or "").strip()
        base_url = str(body.get("base_url") or "").strip()
        save_key = bool(body.get("save_key", False))

        if provider != "auto":
            run_cfg.deep_provider = provider
            run_cfg.deep_model = deep_model or PROVIDERS[provider].default_deep_model
            if fast_provider and fast_provider in PROVIDERS:
                run_cfg.fast_provider = fast_provider
                run_cfg.fast_model = fast_model or PROVIDERS[fast_provider].default_fast_model
            else:
                run_cfg.fast_provider = provider
                run_cfg.fast_model = fast_model or PROVIDERS[provider].default_fast_model

        if api_key and provider in PROVIDERS and PROVIDERS[provider].auth_mode == "api_key":
            run_cfg.api_keys[provider] = api_key
            if save_key and not sess.is_guest:
                self.store.save_vault_secret(sess.user_id, sess.vault_key, provider, api_key, base_url=base_url)
            elif save_key and sess.is_guest:
                sess.ephemeral_keys[provider] = api_key

        if fast_api_key and fast_provider in PROVIDERS and PROVIDERS[fast_provider].auth_mode == "api_key":
            run_cfg.api_keys[fast_provider] = fast_api_key
            if save_key and not sess.is_guest:
                self.store.save_vault_secret(sess.user_id, sess.vault_key, fast_provider, fast_api_key)

        if base_url and provider in PROVIDERS:
            run_cfg.base_urls[provider] = base_url

        max_cost = float(body.get("max_cost_usd", run_cfg.budget.max_cost_usd))
        max_time = int(body.get("max_time_sec", run_cfg.budget.max_time_sec))
        max_reqs = int(body.get("max_requests", run_cfg.budget.max_requests))
        cas_bound = int(body.get("cas_bound", run_cfg.cas_default_bound))
        cert_n = int(body.get("bounded_cert_n", run_cfg.bounded_certificate_n))

        run_cfg.cas_default_bound = max(10, min(100000, cas_bound))
        run_cfg.bounded_certificate_n = max(5, min(80, cert_n))
        budget = BudgetPolicy(
            max_requests=max(0, min(100, max_reqs)),
            max_tokens=run_cfg.budget.max_tokens,
            max_cost_usd=max(0.0, max_cost),
            max_time_sec=max(5, min(3600, max_time)),
            enable_prompt_cache=True,
            enable_response_cache=True,
            fuse_stage1_and_cas=True,
        )
        run_cfg.budget = budget

        job_id = f"job_{int(time.time())}_{uuid.uuid4().hex[:8]}"
        job = SolveJob(job_id=job_id, owner_user_id=sess.user_id, target=target)
        with self._lock:
            self.jobs[job_id] = job

        def _worker() -> None:
            try:
                pipe = ConjecturePipeline(
                    cfg=run_cfg,
                    workspace_root=self.project_dir,
                    override_budget=budget,
                    on_event=job.push_event,
                    cancel_event=job.cancel_event,
                )
                pipe.store = self.store
                outcome = pipe.solve(target)
                job.finish(outcome)
            except Exception as exc:
                safe_err = redact_secrets(str(exc), run_cfg.api_keys.values())
                job.push_event("ERROR", safe_err)
                job.fail(safe_err)
            finally:
                # Immediately scrub decrypted / ephemeral API keys from job RAM!
                run_cfg.api_keys.clear()

        threading.Thread(target=_worker, name=f"solve-{job_id}", daemon=True).start()
        return job

    def get_job_for_user(self, job_id: str, user_id: str) -> Optional[SolveJob]:
        job = self.jobs.get(job_id)
        if not job or job.owner_user_id != user_id:
            return None
        return job

    def cancel_job_for_user(self, job_id: str, user_id: str) -> bool:
        job = self.get_job_for_user(job_id, user_id)
        if not job:
            return False
        job.cancel_event.set()
        job.push_event("CANCEL", "User requested early stop — exporting verified partial progress...")
        return True

    def start_cli_login(self, sess: ActiveSession, service: str) -> Dict[str, Any]:
        """Spawns official OAuth web-link login inside THIS user's `0700` isolated `tenant_home`!"""
        svc = service.strip().lower()
        mapping = {
            "gemini": "gemini-login",
            "chatgpt": "chatgpt-login",
            "claude": "claude-login",
        }
        if svc not in mapping:
            raise ValueError(f"Unsupported account service `{service}`.")

        pname = mapping[svc]
        spec = PROVIDERS[pname]
        tenant_cfg = self._make_isolated_base_config(sess)
        binary = find_cli_binary(spec, tenant_cfg)
        if not binary:
            return {
                "status": "cli_missing",
                "service": svc,
                "provider_id": pname,
                "display_name": spec.display_name,
                "install_cmd": spec.cli_install_cmd,
                "login_cmd": spec.cli_login_cmd,
                "message": (
                    f"Official `{spec.cli_binary}` CLI is not installed on the server host. "
                    "Run `./cforge setup-oauth-clis` or use OpenRouter Web OAuth / API Key."
                ),
            }

        # Terminate any previous active login session for this user/service (frees loopback port 1455 cleanly)
        with self._lock:
            for old in list(self.login_sessions.values()):
                if old.status == "running" and (
                    old.owner_user_id == sess.user_id or (svc == "chatgpt" and time.monotonic() - old.created_monotonic > 120)
                ):
                    old.terminate()

        t_home = get_tenant_home(sess.user_id)
        safe_env = {
            "PATH": _augmented_path(),
            "HOME": str(t_home),
            "XDG_CONFIG_HOME": str(t_home / ".config"),
            "CODEX_HOME": str(t_home / ".codex"),
            "NO_COLOR": "1",
            "NO_BROWSER": "true",
            "BROWSER": "echo",
            "TERM": "xterm-256color",
        }

        if svc == "gemini":
            # Pre-seed oauth-personal in this user's isolated .gemini/settings.json so Gemini CLI
            # immediately prints the Google Sign-In URL (`accounts.google.com`) without TUI menus!
            gdir = t_home / ".gemini"
            gdir.mkdir(parents=True, exist_ok=True)
            gset_file = gdir / "settings.json"
            gset: Dict[str, Any] = {}
            if gset_file.exists():
                try:
                    gset = json.loads(gset_file.read_text(encoding="utf-8"))
                except Exception:
                    gset = {}
            gset.setdefault("security", {}).setdefault("auth", {})["selectedType"] = "oauth-personal"
            gset_file.write_text(json.dumps(gset, indent=2), encoding="utf-8")
            cmd = [binary, "--skip-trust"]
        elif svc == "chatgpt":
            # `codex login` generates the exact VS-Code-style `https://auth.openai.com/oauth/authorize?...` PKCE link!
            (t_home / ".codex").mkdir(parents=True, exist_ok=True)
            cmd = [binary, "login"]
        else:
            cmd = [binary, "auth", "login"]

        session_id = f"auth_{svc}_{uuid.uuid4().hex[:8]}"
        lsess = CLILoginSession(
            session_id=session_id,
            owner_user_id=sess.user_id,
            service=svc,
            provider_id=pname,
            tenant_home=t_home,
        )

        if _pty is not None:
            master_fd, slave_fd = _pty.openpty()
            if _fcntl is not None and _termios is not None and _struct is not None:
                try:
                    # Wide 1000-column PTY prevents terminal soft-wrapping inside long OAuth URLs
                    _fcntl.ioctl(slave_fd, _termios.TIOCSWINSZ, _struct.pack("HHHH", 40, 1000, 0, 0))
                except OSError:
                    pass
            proc = subprocess.Popen(
                cmd,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                env=safe_env,
                cwd=str(t_home),
                close_fds=True,
            )
            os.close(slave_fd)
            lsess.proc = proc
            lsess.master_fd = master_fd
        else:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=safe_env,
                cwd=str(t_home),
                text=True,
            )
            lsess.proc = proc

        with self._lock:
            self.login_sessions[session_id] = lsess

        def _reader() -> None:
            try:
                if lsess.master_fd is not None:
                    while True:
                        # Auto-expire abandoned login subprocess after 180s
                        if time.monotonic() - lsess.created_monotonic > 180:
                            lsess.terminate()
                            break
                        # Check if credentials file just landed in isolated sandbox (crucial for interactive `gemini` TUI!)
                        if is_cli_authenticated(spec, tenant_cfg):
                            with lsess.lock:
                                lsess.status = "succeeded"
                            lsess.terminate()
                            break
                        rlist, _, _ = select.select([lsess.master_fd], [], [], 0.4)
                        if rlist:
                            try:
                                data = os.read(lsess.master_fd, 4096)
                                if not data:
                                    break
                                lsess.append_output(data.decode("utf-8", errors="replace"))
                            except OSError:
                                break
                        if lsess.proc and lsess.proc.poll() is not None:
                            break
                elif lsess.proc and lsess.proc.stdout:
                    for line in lsess.proc.stdout:
                        lsess.append_output(line)
            finally:
                rc = lsess.proc.wait() if lsess.proc else 1
                authed_now = is_cli_authenticated(spec, tenant_cfg)
                with lsess.lock:
                    if authed_now or rc == 0:
                        lsess.status = "succeeded"
                    elif lsess.status == "running":
                        lsess.status = "failed"
                if lsess.master_fd is not None:
                    try:
                        os.close(lsess.master_fd)
                    except OSError:
                        pass
                    lsess.master_fd = None

        threading.Thread(target=_reader, name=f"auth-{session_id}", daemon=True).start()
        # Wait up to 6.5s until the official OAuth URL is captured so the frontend opens it in 1 click!
        deadline = time.monotonic() + 6.5
        while time.monotonic() < deadline and not lsess.auth_url and lsess.status == "running":
            time.sleep(0.08)
        return lsess.to_dict()

    def get_cli_login_for_user(self, session_id: str, user_id: str) -> Optional[CLILoginSession]:
        ls = self.login_sessions.get(session_id)
        if not ls or ls.owner_user_id != user_id:
            return None
        return ls

    def send_cli_login_input(self, sess: ActiveSession, session_id: str, user_input: str) -> Dict[str, Any]:
        """
        Accepts EITHER:
        1. A redirected loopback callback URL (`http://localhost:1455/auth/callback?code=...&state=...`) when the user
           authorized ChatGPT/Codex from a remote browser — safely validated against `expected_callback_port` (zero SSRF!)
           and relayed directly to `127.0.0.1:<expected_port>` inside the server!
        2. A one-time OAuth authorization code (from Google Sign-In or Claude Sign-In) piped directly to the CLI's PTY!
        """
        lsess = self.get_cli_login_for_user(session_id, sess.user_id)
        if not lsess:
            raise ValueError("Login session not found.")

        val = user_input.strip()
        if not val:
            raise ValueError("Authorization code or callback URL cannot be empty.")

        # Case A: Remote Loopback Callback Relay (VS Code Remote-SSH style!)
        if lsess.expected_callback_port and (
            val.startswith("http://localhost:")
            or val.startswith("http://127.0.0.1:")
            or val.startswith("/auth/callback?")
            or ("code=" in val and "state=" in val)
        ):
            if val.startswith("http://"):
                parsed_cb = urllib.parse.urlparse(val)
                if parsed_cb.hostname not in ("localhost", "127.0.0.1") or parsed_cb.port != lsess.expected_callback_port:
                    raise ValueError(
                        f"Callback URL port must match the active login listener port ({lsess.expected_callback_port})."
                    )
                path_and_query = f"{parsed_cb.path or '/'}?{parsed_cb.query}"
            elif val.startswith("/"):
                path_and_query = val
            else:
                q = val.lstrip("?")
                path_and_query = f"{lsess.expected_callback_path or '/auth/callback'}?{q}"

            relay_url = f"http://127.0.0.1:{lsess.expected_callback_port}{path_and_query}"
            try:
                with urllib.request.urlopen(relay_url, timeout=10) as r:
                    _ = r.read(512)
            except urllib.error.HTTPError:
                pass
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and lsess.status == "running":
                time.sleep(0.1)
            return lsess.to_dict()

        # Case B: Authorization Code piped into PTY stdin (`gemini` or `claude auth login`)
        # If user pasted a URL containing `?code=...`, extract the `code` query parameter automatically!
        if val.startswith("http") and "code=" in val:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(val).query)
            if qs.get("code"):
                val = qs["code"][0]

        payload = (val + "\r").encode("utf-8")
        if lsess.master_fd is not None:
            os.write(lsess.master_fd, payload)
        elif lsess.proc and lsess.proc.stdin:
            lsess.proc.stdin.write(val + "\n")
            lsess.proc.stdin.flush()

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and lsess.status == "running":
            time.sleep(0.15)
        return lsess.to_dict()

    def disconnect_cli_account(self, sess: ActiveSession, service: str) -> Dict[str, Any]:
        """Removes ONLY this user's isolated OAuth credentials for `service`."""
        t_home = get_tenant_home(sess.user_id)
        svc = service.strip().lower()
        targets: List[Path] = []
        if svc == "gemini":
            targets = [t_home / ".gemini" / "oauth_creds.json", t_home / ".gemini" / "google_accounts.json"]
        elif svc == "chatgpt":
            targets = [t_home / ".codex" / "auth.json"]
        elif svc == "claude":
            targets = [t_home / ".claude" / ".credentials.json", t_home / ".claude.json"]
        for p in targets:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
        return {"disconnected": True, "service": svc}


class ConjectureForgeWebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: Tuple[str, int], app: ConjectureForgeWebApp) -> None:
        self.app = app
        super().__init__(server_address, _ForgeRequestHandler)


class _ForgeRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def app(self) -> ConjectureForgeWebApp:
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        if os.environ.get("CFORGE_WEB_VERBOSE"):
            super().log_message(fmt, *args)

    def _add_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'",
        )

    def _is_https(self) -> bool:
        return self.headers.get("X-Forwarded-Proto", "").lower() == "https"

    def _build_session_cookie(self, token: str, max_age: int = 43200) -> str:
        parts = [
            f"{SESSION_COOKIE_NAME}={token}",
            "Path=/",
            "HttpOnly",
            "SameSite=Strict",
            f"Max-Age={max_age}",
        ]
        if self._is_https():
            parts.append("Secure")
        return "; ".join(parts)

    def _read_session_cookie(self) -> str:
        raw_cookie = self.headers.get("Cookie") or ""
        if not raw_cookie:
            return ""
        jar = http.cookies.SimpleCookie()
        try:
            jar.load(raw_cookie)
        except http.cookies.CookieError:
            return ""
        morsel = jar.get(SESSION_COOKIE_NAME)
        return morsel.value if morsel else ""

    def _require_auth(self, check_csrf: bool = False) -> Optional[ActiveSession]:
        token = self._read_session_cookie()
        sess = self.app.sessions.get_session(token)
        if not sess:
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Authentication required", "authenticated": False})
            return None
        if check_csrf:
            header_csrf = (self.headers.get("X-CSRF-Token") or "").strip()
            if not header_csrf or not hmac.compare_digest(header_csrf, sess.csrf_token):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "CSRF token validation failed"})
                return None
        return sess

    def _send_json(self, status: int, data: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._add_security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store, private")
        if extra_headers:
            for hk, hv in extra_headers.items():
                self.send_header(hk, hv)
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, html_bytes: bytes) -> None:
        self.send_response(HTTPStatus.OK)
        self._add_security_headers()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html_bytes)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(html_bytes)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > 2_000_000:
            raise ValueError("Request payload too large")
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw) if raw.strip() else {}

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            index_file = self.app.static_dir / "index.html"
            if not index_file.exists():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Frontend index.html missing"})
                return
            self._send_html(index_file.read_bytes())
            return

        if path == "/api/auth/me":
            token = self._read_session_cookie()
            sess = self.app.sessions.get_session(token)
            if not sess:
                self._send_json(HTTPStatus.OK, {"authenticated": False})
                return
            self._send_json(
                HTTPStatus.OK,
                {
                    "authenticated": True,
                    "user": {
                        "user_id": sess.user_id,
                        "username": sess.username,
                        "is_guest": sess.is_guest,
                    },
                    "csrf_token": sess.csrf_token,
                },
            )
            return

        # All endpoints below strictly require an authenticated user session!
        sess = self._require_auth(check_csrf=False)
        if not sess:
            return

        if path == "/api/bootstrap":
            self._send_json(HTTPStatus.OK, self.app.get_bootstrap_payload(sess))
            return

        if path == "/api/ledger":
            self._send_json(HTTPStatus.OK, self.app.store.get_global_ledger_summary(owner_user_id=sess.user_id))
            return

        if path.startswith("/api/runs/"):
            run_id = path.rsplit("/", 1)[-1]
            row = self.app.store.get_run_for_user(run_id, owner_user_id=sess.user_id)
            if not row:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Run not found or access denied"})
                return
            self._send_json(HTTPStatus.OK, row)
            return

        if path.startswith("/api/solve/job/"):
            job_id = path.rsplit("/", 1)[-1]
            job = self.app.get_job_for_user(job_id, sess.user_id)
            if not job:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Job not found or access denied"})
                return
            with job.cond:
                payload = {
                    "job_id": job.job_id,
                    "status": job.status,
                    "events": list(job.events),
                    "outcome": job.outcome,
                    "error": job.error,
                }
            self._send_json(HTTPStatus.OK, payload)
            return

        if path.startswith("/api/solve/stream/"):
            job_id = path.rsplit("/", 1)[-1]
            job = self.app.get_job_for_user(job_id, sess.user_id)
            if not job:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Job not found or access denied"})
                return
            self._stream_job_sse(job)
            return

        if path.startswith("/api/auth/cli-login/poll/"):
            sid = path.rsplit("/", 1)[-1]
            ls = self.app.get_cli_login_for_user(sid, sess.user_id)
            if not ls:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Login session not found or access denied"})
                return
            self._send_json(HTTPStatus.OK, ls.to_dict())
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        client_ip = self.client_address[0] if self.client_address else "unknown"

        try:
            body = self._read_json_body()
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON payload: {exc}"})
            return

        try:
            # Public Auth Entrypoints (Register / Login / Ephemeral Guest)
            if path == "/api/auth/register":
                raw_tok, sess = self.app.register_and_login(
                    str(body.get("username") or ""),
                    str(body.get("password") or ""),
                )
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "authenticated": True,
                        "user": {"user_id": sess.user_id, "username": sess.username, "is_guest": False},
                        "csrf_token": sess.csrf_token,
                    },
                    extra_headers={"Set-Cookie": self._build_session_cookie(raw_tok)},
                )
                return

            if path == "/api/auth/login":
                raw_tok, sess = self.app.login_existing(
                    str(body.get("username") or ""),
                    str(body.get("password") or ""),
                    client_ip=client_ip,
                )
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "authenticated": True,
                        "user": {"user_id": sess.user_id, "username": sess.username, "is_guest": False},
                        "csrf_token": sess.csrf_token,
                    },
                    extra_headers={"Set-Cookie": self._build_session_cookie(raw_tok)},
                )
                return

            if path == "/api/auth/guest":
                raw_tok, sess = self.app.create_ephemeral_guest()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "authenticated": True,
                        "user": {"user_id": sess.user_id, "username": sess.username, "is_guest": True},
                        "csrf_token": sess.csrf_token,
                    },
                    extra_headers={"Set-Cookie": self._build_session_cookie(raw_tok, max_age=14400)},
                )
                return

            # All state-changing endpoints below require BOTH authenticated session AND valid X-CSRF-Token!
            sess = self._require_auth(check_csrf=True)
            if not sess:
                return

            if path == "/api/auth/logout":
                self.app.logout_session(self._read_session_cookie())
                self._send_json(
                    HTTPStatus.OK,
                    {"logged_out": True},
                    extra_headers={"Set-Cookie": self._build_session_cookie("", max_age=0)},
                )
                return

            if path == "/api/user/wipe":
                self.app.wipe_user_workspace(sess)
                self._send_json(HTTPStatus.OK, {"wiped": True})
                return

            if path == "/api/vault/save":
                res = self.app.save_user_key(sess, body)
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/vault/delete":
                res = self.app.delete_user_key(sess, str(body.get("provider") or ""))
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/oauth/openrouter/exchange":
                res = self.app.exchange_openrouter_pkce(sess, body)
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/solve/start":
                job = self.app.start_solve_job(sess, body)
                self._send_json(HTTPStatus.OK, {"job_id": job.job_id, "status": job.status})
                return

            if path.startswith("/api/solve/cancel/"):
                job_id = path.rsplit("/", 1)[-1]
                ok = self.app.cancel_job_for_user(job_id, sess.user_id)
                self._send_json(HTTPStatus.OK if ok else HTTPStatus.NOT_FOUND, {"cancelled": ok})
                return

            if path == "/api/auth/cli-login/disconnect":
                svc = str(body.get("service") or "")
                res = self.app.disconnect_cli_account(sess, svc)
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/auth/cli-login/start":
                svc = str(body.get("service") or "")
                res = self.app.start_cli_login(sess, svc)
                self._send_json(HTTPStatus.OK, res)
                return

            if path.startswith("/api/auth/cli-login/input/"):
                sid = path.rsplit("/", 1)[-1]
                code = str(body.get("code") or "")
                res = self.app.send_cli_login_input(sess, sid, code)
                self._send_json(HTTPStatus.OK, res)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown POST endpoint: {path}"})
        except PermissionError as exc:
            self._send_json(HTTPStatus.TOO_MANY_REQUESTS, {"error": str(exc)})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": redact_secrets(str(exc))})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": redact_secrets(str(exc))})

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        sess = self._require_auth(check_csrf=True)
        if not sess:
            return
        if path.startswith("/api/runs/"):
            run_id = path.rsplit("/", 1)[-1]
            deleted = self.app.store.delete_run_for_user(run_id, owner_user_id=sess.user_id)
            self._send_json(HTTPStatus.OK if deleted else HTTPStatus.NOT_FOUND, {"deleted": deleted})
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown DELETE endpoint: {path}"})

    def _stream_job_sse(self, job: SolveJob) -> None:
        self.close_connection = True
        self.send_response(HTTPStatus.OK)
        self._add_security_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store, private")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        cursor = 0
        try:
            while True:
                with job.cond:
                    while cursor >= len(job.events) and job.status == "running":
                        job.cond.wait(timeout=10.0)
                        if cursor >= len(job.events) and job.status == "running":
                            self.wfile.write(b": heartbeat\n\n")
                            self.wfile.flush()

                    pending = job.events[cursor:]
                    cursor = len(job.events)
                    status = job.status
                    outcome = job.outcome
                    err = job.error

                for ev in pending:
                    msg_bytes = f"event: stage\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8")
                    self.wfile.write(msg_bytes)
                    self.wfile.flush()

                if status != "running":
                    final_payload = {"status": status, "outcome": outcome, "error": err}
                    done_bytes = f"event: done\ndata: {json.dumps(final_payload, ensure_ascii=False)}\n\n".encode("utf-8")
                    self.wfile.write(done_bytes)
                    self.wfile.flush()
                    break
        except (BrokenPipeError, ConnectionResetError):
            return


def create_http_server(
    host: str = "0.0.0.0",
    port: int = 7860,
    project_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> ConjectureForgeWebServer:
    app = ConjectureForgeWebApp(project_dir=project_dir, db_path=db_path)
    return ConjectureForgeWebServer((host, port), app)


def run_web_server(
    host: str = "0.0.0.0",
    port: int = 7860,
    project_dir: Optional[Path] = None,
) -> None:
    srv = create_http_server(host=host, port=port, project_dir=project_dir)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
