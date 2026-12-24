"""Zero-extra-dependency Multi-Threaded Web Studio Server (REST + SSE + Official CLI Login PTY Bridge)."""

from __future__ import annotations

import copy
import json
import os
import re
import select
import subprocess
import threading
import time
import urllib.parse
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
from conjecture_forge.integrations import write_official_cli_integrations
from conjecture_forge.lean.workspace import LeanWorkspace
from conjecture_forge.providers.registry import (
    PROVIDERS,
    check_cli_auth_hint,
    find_cli_binary,
    resolve_api_key,
    resolve_base_url,
    resolve_provider_name,
)

try:
    import pty as _pty
except ImportError:
    _pty = None


ANSI_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
URL_RE = re.compile(r"https://[^\s\"'<>]+")
DEVICE_CODE_RE = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4,5}\b")


@dataclass
class SolveJob:
    job_id: str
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
                    "message": message,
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
            self.error = err_msg
            self.status = "error"
            self.cond.notify_all()


@dataclass
class CLILoginSession:
    session_id: str
    service: str
    provider_id: str
    status: str = "running"  # "running" | "succeeded" | "failed"
    auth_url: str = ""
    device_code: str = ""
    output_lines: List[str] = field(default_factory=list)
    proc: Optional[subprocess.Popen] = None
    master_fd: Optional[int] = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def append_output(self, chunk: str) -> None:
        clean = ANSI_RE.sub("", chunk).replace("\r", "\n")
        with self.lock:
            for line in clean.splitlines():
                s = line.strip()
                if not s:
                    continue
                self.output_lines.append(s)
                if not self.auth_url:
                    m_url = URL_RE.search(s)
                    if m_url:
                        self.auth_url = m_url.group(0).rstrip(".,)")
                if not self.device_code:
                    m_code = DEVICE_CODE_RE.search(s)
                    if m_code:
                        self.device_code = m_code.group(0)
            if len(self.output_lines) > 80:
                self.output_lines = self.output_lines[-80:]

    def to_dict(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "session_id": self.session_id,
                "service": self.service,
                "provider_id": self.provider_id,
                "status": self.status,
                "auth_url": self.auth_url,
                "device_code": self.device_code,
                "output": "\n".join(self.output_lines[-25:]),
            }


class ConjectureForgeWebApp:
    """Application state & business logic for ConjectureForge Web Studio."""

    def __init__(self, project_dir: Optional[Path] = None) -> None:
        self.project_dir = (project_dir or Path(__file__).resolve().parents[2]).resolve()
        self.static_dir = Path(__file__).resolve().parent / "static"
        self.jobs: Dict[str, SolveJob] = {}
        self.login_sessions: Dict[str, CLILoginSession] = {}
        self._lock = threading.Lock()

    def get_bootstrap_payload(self) -> Dict[str, Any]:
        cfg = ForgeConfig.load(self.project_dir)
        ws = LeanWorkspace(self.project_dir / "lean_workspace")
        store = ProofStore()

        try:
            import sympy

            sympy_ver = sympy.__version__
        except ImportError:
            sympy_ver = ""

        providers_list = []
        for name, spec in PROVIDERS.items():
            cli_ok, cli_hint = (False, "")
            has_key = False
            if spec.auth_mode == "cli_login":
                cli_ok, cli_hint = check_cli_auth_hint(spec, cfg)
            elif spec.auth_mode == "api_key":
                has_key = bool(resolve_api_key(spec, cfg))
            providers_list.append(
                {
                    "id": name,
                    "display_name": spec.display_name,
                    "auth_mode": spec.auth_mode,
                    "region": spec.region,
                    "default_deep_model": spec.default_deep_model,
                    "default_fast_model": spec.default_fast_model,
                    "default_base_url": resolve_base_url(spec, cfg),
                    "env_vars": spec.env_vars,
                    "has_saved_key": has_key,
                    "cli_installed": cli_ok,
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
            "health": {
                "lean_available": ws.is_available(),
                "lean_version": ws.get_version() if ws.is_available() else "Not installed",
                "sympy_version": sympy_ver,
            },
            "defaults": {
                "deep_provider": cfg.deep_provider,
                "deep_model": cfg.deep_model,
                "fast_provider": cfg.fast_provider,
                "fast_model": cfg.fast_model,
                "max_cost_usd": cfg.budget.max_cost_usd,
                "max_time_sec": cfg.budget.max_time_sec,
                "max_requests": cfg.budget.max_requests,
                "cas_bound": cfg.cas_default_bound,
                "bounded_cert_n": cfg.bounded_certificate_n,
            },
            "providers": providers_list,
            "benchmarks": benchmarks_list,
            "ledger": store.get_global_ledger_summary(),
        }

    def load_artifact_by_conjecture(self, conjecture_id: str) -> Dict[str, Any]:
        safe_id = "".join(c for c in conjecture_id if c.isalnum() or c in ("_", "-"))
        lean_file = self.project_dir / "lean_workspace" / "Verified" / f"{safe_id}.lean"
        report_file = self.project_dir / "reports" / f"{safe_id}_report.md"
        return {
            "conjecture_id": safe_id,
            "lean_code": lean_file.read_text(encoding="utf-8") if lean_file.exists() else "",
            "report_markdown": report_file.read_text(encoding="utf-8") if report_file.exists() else "",
            "lean_path": str(lean_file) if lean_file.exists() else "",
            "report_path": str(report_file) if report_file.exists() else "",
        }

    def start_solve_job(self, body: Dict[str, Any]) -> SolveJob:
        target = str(body.get("target") or "").strip()
        if not target:
            raise ValueError("Conjecture / problem input (`target`) cannot be empty.")

        base_cfg = ForgeConfig.load(self.project_dir)
        run_cfg = copy.deepcopy(base_cfg)

        provider = resolve_provider_name(str(body.get("provider") or "auto"))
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
            if save_key:
                base_cfg.api_keys[provider] = api_key
        if fast_api_key and fast_provider in PROVIDERS and PROVIDERS[fast_provider].auth_mode == "api_key":
            run_cfg.api_keys[fast_provider] = fast_api_key
            if save_key:
                base_cfg.api_keys[fast_provider] = fast_api_key
        if base_url and provider in PROVIDERS:
            run_cfg.base_urls[provider] = base_url
            if save_key:
                base_cfg.base_urls[provider] = base_url
        if save_key:
            base_cfg.save()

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

        job_id = f"job_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        job = SolveJob(job_id=job_id, target=target)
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
                outcome = pipe.solve(target)
                job.finish(outcome)
            except Exception as exc:
                job.push_event("ERROR", str(exc))
                job.fail(str(exc))

        t = threading.Thread(target=_worker, name=f"solve-{job_id}", daemon=True)
        t.start()
        return job

    def cancel_job(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job:
            return False
        job.cancel_event.set()
        job.push_event("CANCEL", "User requested early stop — wrapping up and exporting verified partial progress...")
        return True

    def start_cli_login(self, service: str) -> Dict[str, Any]:
        """Initiates an official CLI login session (`gemini`, `codex`, or `claude`) via PTY/subprocess."""
        svc = service.strip().lower()
        mapping = {
            "gemini": "gemini-login",
            "chatgpt": "chatgpt-login",
            "claude": "claude-login",
        }
        if svc not in mapping:
            raise ValueError(f"Unsupported account service `{service}`. Choose gemini, chatgpt, or claude.")

        pname = mapping[svc]
        spec = PROVIDERS[pname]
        cfg = ForgeConfig.load(self.project_dir)
        write_official_cli_integrations(self.project_dir)

        binary = find_cli_binary(spec, cfg)
        if not binary:
            return {
                "status": "cli_missing",
                "service": svc,
                "provider_id": pname,
                "display_name": spec.display_name,
                "install_cmd": spec.cli_install_cmd,
                "login_cmd": spec.cli_login_cmd,
                "message": (
                    f"Official `{spec.cli_binary}` CLI is not installed on this host yet. "
                    f"Install it via `{spec.cli_install_cmd}` to enable browser/device OAuth login, "
                    "or switch to the API Key tab for instant zero-install execution."
                ),
            }

        # Construct official headless/device login command
        env = os.environ.copy()
        env["NO_COLOR"] = "1"
        env["NO_BROWSER"] = "true"
        env["BROWSER"] = "echo"

        if svc == "chatgpt":
            cmd = [binary, "login", "--device-auth"]
        elif svc == "claude":
            cmd = [binary, "login"]
        else:
            cmd = [binary]

        session_id = f"auth_{svc}_{uuid.uuid4().hex[:6]}"
        sess = CLILoginSession(session_id=session_id, service=svc, provider_id=pname)

        if _pty is not None:
            master_fd, slave_fd = _pty.openpty()
            proc = subprocess.Popen(
                cmd,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                env=env,
                cwd=str(self.project_dir),
                close_fds=True,
            )
            os.close(slave_fd)
            sess.proc = proc
            sess.master_fd = master_fd
        else:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                cwd=str(self.project_dir),
                text=True,
            )
            sess.proc = proc

        with self._lock:
            self.login_sessions[session_id] = sess

        def _reader() -> None:
            try:
                if sess.master_fd is not None:
                    while True:
                        rlist, _, _ = select.select([sess.master_fd], [], [], 0.5)
                        if rlist:
                            try:
                                data = os.read(sess.master_fd, 4096)
                                if not data:
                                    break
                                sess.append_output(data.decode("utf-8", errors="replace"))
                            except OSError:
                                break
                        if sess.proc and sess.proc.poll() is not None:
                            break
                elif sess.proc and sess.proc.stdout:
                    for line in sess.proc.stdout:
                        sess.append_output(line)
            finally:
                rc = sess.proc.wait() if sess.proc else 1
                with sess.lock:
                    sess.status = "succeeded" if rc == 0 else "failed"
                if sess.master_fd is not None:
                    try:
                        os.close(sess.master_fd)
                    except OSError:
                        pass
                    sess.master_fd = None

        threading.Thread(target=_reader, name=f"auth-{session_id}", daemon=True).start()
        # Wait briefly (up to 1.2s) so any immediate device-code or OAuth URL is already in the first response
        deadline = time.monotonic() + 1.2
        while time.monotonic() < deadline and not sess.auth_url and sess.status == "running":
            time.sleep(0.1)
        return sess.to_dict()

    def send_cli_login_input(self, session_id: str, user_input: str) -> Dict[str, Any]:
        sess = self.login_sessions.get(session_id)
        if not sess:
            raise ValueError(f"Unknown login session: {session_id}")
        payload = (user_input.strip() + "\n").encode("utf-8")
        if sess.master_fd is not None:
            os.write(sess.master_fd, payload)
        elif sess.proc and sess.proc.stdin:
            sess.proc.stdin.write(user_input.strip() + "\n")
            sess.proc.stdin.flush()
        time.sleep(0.3)
        return sess.to_dict()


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
        # Keep console clean unless CFORGE_WEB_VERBOSE is set
        if os.environ.get("CFORGE_WEB_VERBOSE"):
            super().log_message(fmt, *args)

    def _send_json(self, status: int, data: Any) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, html_bytes: bytes) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html_bytes)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(html_bytes)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw) if raw.strip() else {}

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            index_file = self.app.static_dir / "index.html"
            if not index_file.exists():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Frontend index.html missing"})
                return
            self._send_html(index_file.read_bytes())
            return

        if path == "/api/bootstrap":
            self._send_json(HTTPStatus.OK, self.app.get_bootstrap_payload())
            return

        if path == "/api/ledger":
            self._send_json(HTTPStatus.OK, ProofStore().get_global_ledger_summary())
            return

        if path == "/api/artifact":
            cid = (qs.get("conjecture_id") or [""])[0]
            self._send_json(HTTPStatus.OK, self.app.load_artifact_by_conjecture(cid))
            return

        if path.startswith("/api/solve/job/"):
            job_id = path.rsplit("/", 1)[-1]
            job = self.app.jobs.get(job_id)
            if not job:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Job `{job_id}` not found"})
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
            job = self.app.jobs.get(job_id)
            if not job:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Job `{job_id}` not found"})
                return
            self._stream_job_sse(job)
            return

        if path.startswith("/api/auth/cli-login/poll/"):
            sid = path.rsplit("/", 1)[-1]
            sess = self.app.login_sessions.get(sid)
            if not sess:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Login session `{sid}` not found"})
                return
            self._send_json(HTTPStatus.OK, sess.to_dict())
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json_body()
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON payload: {exc}"})
            return

        try:
            if path == "/api/solve/start":
                job = self.app.start_solve_job(body)
                self._send_json(HTTPStatus.OK, {"job_id": job.job_id, "status": job.status})
                return

            if path.startswith("/api/solve/cancel/"):
                job_id = path.rsplit("/", 1)[-1]
                ok = self.app.cancel_job(job_id)
                self._send_json(HTTPStatus.OK if ok else HTTPStatus.NOT_FOUND, {"cancelled": ok})
                return

            if path == "/api/auth/save-key":
                prov = resolve_provider_name(str(body.get("provider") or ""))
                key = str(body.get("api_key") or "").strip()
                base_url = str(body.get("base_url") or "").strip()
                if prov not in PROVIDERS or PROVIDERS[prov].auth_mode != "api_key":
                    raise ValueError(f"Invalid API-key provider `{prov}`")
                if not key:
                    raise ValueError("API key cannot be empty")
                cfg = ForgeConfig.load(self.app.project_dir)
                cfg.api_keys[prov] = key
                if base_url:
                    cfg.base_urls[prov] = base_url
                saved_path = cfg.save()
                self._send_json(HTTPStatus.OK, {"saved": True, "provider": prov, "path": str(saved_path)})
                return

            if path == "/api/auth/cli-login/start":
                svc = str(body.get("service") or "")
                res = self.app.start_cli_login(svc)
                self._send_json(HTTPStatus.OK, res)
                return

            if path.startswith("/api/auth/cli-login/input/"):
                sid = path.rsplit("/", 1)[-1]
                code = str(body.get("code") or "")
                res = self.app.send_cli_login_input(sid, code)
                self._send_json(HTTPStatus.OK, res)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown POST endpoint: {path}"})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def _stream_job_sse(self, job: SolveJob) -> None:
        self.close_connection = True
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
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
                            # Heartbeat comment keeps proxies alive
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
    host: str = "127.0.0.1",
    port: int = 7860,
    project_dir: Optional[Path] = None,
) -> ConjectureForgeWebServer:
    app = ConjectureForgeWebApp(project_dir=project_dir)
    return ConjectureForgeWebServer((host, port), app)


def run_web_server(
    host: str = "127.0.0.1",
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
