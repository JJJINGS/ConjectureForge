"""SQLite persistence for Multi-Tenant Users, Encrypted Vaults, Isolated Proof Runs, and Ledgers."""

from __future__ import annotations

import base64
import re
import secrets
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from conjecture_forge.config import ForgeConfig
from conjecture_forge.providers.clients import LLMResponse
from conjecture_forge.security import (
    decrypt_secret,
    derive_vault_key,
    encrypt_secret,
    hash_password,
    mask_api_key,
    verify_password,
    wipe_tenant_home,
)


USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,32}$")


class ProofStore:
    """Thread-safe SQLite store with strict per-user (`owner_user_id`) isolation & AES-256-GCM key vault."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = db_path or ForgeConfig.db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT UNIQUE NOT NULL COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    auth_salt TEXT NOT NULL,
                    vault_salt TEXT NOT NULL,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS user_vault (
                    user_id TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    encrypted_key TEXT NOT NULL,
                    key_mask TEXT NOT NULL,
                    base_url TEXT DEFAULT '',
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (user_id, provider)
                );

                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    owner_user_id TEXT NOT NULL DEFAULT 'local_cli',
                    conjecture_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    verdict TEXT DEFAULT '',
                    provider_summary TEXT DEFAULT '',
                    requests_used INTEGER DEFAULT 0,
                    cache_hits INTEGER DEFAULT 0,
                    total_tokens INTEGER DEFAULT 0,
                    cached_tokens INTEGER DEFAULT 0,
                    cost_usd REAL DEFAULT 0.0,
                    zero_cost_closed INTEGER DEFAULT 0,
                    lean_file TEXT DEFAULT '',
                    report_file TEXT DEFAULT '',
                    lean_code_text TEXT DEFAULT '',
                    report_md_text TEXT DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS proof_nodes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    node_name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL,
                    axioms TEXT DEFAULT '',
                    lean_snippet TEXT DEFAULT '',
                    updated_at REAL NOT NULL,
                    UNIQUE(run_id, node_name)
                );

                CREATE TABLE IF NOT EXISTS llm_calls (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT,
                    owner_user_id TEXT NOT NULL DEFAULT 'local_cli',
                    stage TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    prompt_tokens INTEGER DEFAULT 0,
                    completion_tokens INTEGER DEFAULT 0,
                    cached_tokens INTEGER DEFAULT 0,
                    cost_usd REAL DEFAULT 0.0,
                    latency_ms INTEGER DEFAULT 0,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS response_cache (
                    cache_key TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    response_text TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )
            # Seamless schema migration for existing v0.1 databases
            existing_run_cols = {r["name"] for r in conn.execute("PRAGMA table_info(runs)").fetchall()}
            for col_def in (
                ("owner_user_id", "TEXT NOT NULL DEFAULT 'local_cli'"),
                ("lean_code_text", "TEXT DEFAULT ''"),
                ("report_md_text", "TEXT DEFAULT ''"),
            ):
                if col_def[0] not in existing_run_cols:
                    conn.execute(f"ALTER TABLE runs ADD COLUMN {col_def[0]} {col_def[1]}")

            existing_call_cols = {r["name"] for r in conn.execute("PRAGMA table_info(llm_calls)").fetchall()}
            if "owner_user_id" not in existing_call_cols:
                conn.execute("ALTER TABLE llm_calls ADD COLUMN owner_user_id TEXT NOT NULL DEFAULT 'local_cli'")

            conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_owner ON runs(owner_user_id, updated_at DESC)")

    # -----------------------------------------------------------------------
    # User Account & Zero-Knowledge AES-256-GCM Vault Management
    # -----------------------------------------------------------------------

    def register_user(self, username: str, password: str) -> Tuple[Dict[str, Any], bytes]:
        uname = username.strip()
        if not USERNAME_RE.match(uname):
            raise ValueError("Username must be 3–32 characters (letters, digits, `_`, `-`, `.`).")
        if len(password) < 8:
            raise ValueError("Password must be at least 8 characters.")

        pw_hash, auth_salt = hash_password(password)
        vault_salt = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        user_id = f"u_{uuid.uuid4().hex[:16]}"
        now = time.time()

        with self._connect() as conn:
            exists = conn.execute("SELECT 1 FROM users WHERE username = ?", (uname,)).fetchone()
            if exists:
                raise ValueError("Username is already taken.")
            conn.execute(
                """
                INSERT INTO users (user_id, username, password_hash, auth_salt, vault_salt, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (user_id, uname, pw_hash, auth_salt, vault_salt, now),
            )

        vault_key = derive_vault_key(password, vault_salt)
        return {"user_id": user_id, "username": uname, "is_guest": False}, vault_key

    def authenticate_user(self, username: str, password: str) -> Optional[Tuple[Dict[str, Any], bytes]]:
        uname = username.strip()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT user_id, username, password_hash, auth_salt, vault_salt FROM users WHERE username = ?",
                (uname,),
            ).fetchone()
        if not row:
            # Perform dummy PBKDF2 work to prevent username-enumeration timing side-channel!
            hash_password(password)
            return None
        if not verify_password(password, str(row["password_hash"]), str(row["auth_salt"])):
            return None
        vault_key = derive_vault_key(password, str(row["vault_salt"]))
        return {"user_id": str(row["user_id"]), "username": str(row["username"]), "is_guest": False}, vault_key

    def save_vault_secret(
        self,
        user_id: str,
        vault_key: bytes,
        provider: str,
        api_key: str,
        base_url: str = "",
    ) -> str:
        aad = f"{user_id}|{provider}"
        enc = encrypt_secret(vault_key, api_key.strip(), aad=aad)
        masked = mask_api_key(api_key)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_vault (user_id, provider, encrypted_key, key_mask, base_url, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, provider) DO UPDATE SET
                    encrypted_key = excluded.encrypted_key,
                    key_mask = excluded.key_mask,
                    base_url = excluded.base_url,
                    updated_at = excluded.updated_at
                """,
                (user_id, provider, enc, masked, base_url.strip(), time.time()),
            )
        return masked

    def delete_vault_secret(self, user_id: str, provider: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM user_vault WHERE user_id = ? AND provider = ?", (user_id, provider))

    def list_vault_masks(self, user_id: str) -> Dict[str, Dict[str, str]]:
        """Returns ONLY non-sensitive masks (`sk-••••xyz`) & base_urls for this authenticated user."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT provider, key_mask, base_url FROM user_vault WHERE user_id = ?",
                (user_id,),
            ).fetchall()
            return {
                str(r["provider"]): {"mask": str(r["key_mask"]), "base_url": str(r["base_url"] or "")}
                for r in rows
            }

    def load_decrypted_vault(self, user_id: str, vault_key: bytes) -> Tuple[Dict[str, str], Dict[str, str]]:
        """Decrypts this user's saved keys into volatile RAM solely for an active solve job."""
        keys: Dict[str, str] = {}
        urls: Dict[str, str] = {}
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT provider, encrypted_key, base_url FROM user_vault WHERE user_id = ?",
                (user_id,),
            ).fetchall()
        for r in rows:
            prov = str(r["provider"])
            try:
                keys[prov] = decrypt_secret(vault_key, str(r["encrypted_key"]), aad=f"{user_id}|{prov}")
                if r["base_url"]:
                    urls[prov] = str(r["base_url"])
            except Exception:
                continue
        return keys, urls

    # -----------------------------------------------------------------------
    # Tenant-Isolated Run & Proof History
    # -----------------------------------------------------------------------

    def create_run(
        self,
        run_id: str,
        conjecture_id: str,
        title: str,
        provider_summary: str,
        owner_user_id: str = "local_cli",
    ) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO runs
                (run_id, owner_user_id, conjecture_id, title, status, provider_summary, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'running', ?, ?, ?)
                """,
                (run_id, owner_user_id, conjecture_id, title, provider_summary, now, now),
            )

    def finish_run(
        self,
        run_id: str,
        status: str,
        verdict: str,
        requests_used: int,
        cache_hits: int,
        total_tokens: int,
        cached_tokens: int,
        cost_usd: float,
        zero_cost_closed: int,
        lean_file: str,
        report_file: str,
        lean_code_text: str = "",
        report_md_text: str = "",
    ) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE runs
                SET status = ?, verdict = ?, requests_used = ?, cache_hits = ?,
                    total_tokens = ?, cached_tokens = ?, cost_usd = ?,
                    zero_cost_closed = ?, lean_file = ?, report_file = ?,
                    lean_code_text = ?, report_md_text = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (
                    status,
                    verdict,
                    requests_used,
                    cache_hits,
                    total_tokens,
                    cached_tokens,
                    cost_usd,
                    zero_cost_closed,
                    lean_file,
                    report_file,
                    lean_code_text,
                    report_md_text,
                    now,
                    run_id,
                ),
            )

    def get_run_for_user(self, run_id: str, owner_user_id: str) -> Optional[Dict[str, Any]]:
        """Strict tenant-scoped run lookup — returns None if run belongs to another user!"""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT run_id, conjecture_id, title, status, verdict, requests_used,
                       zero_cost_closed, total_tokens, cost_usd, lean_code_text, report_md_text, updated_at
                FROM runs
                WHERE run_id = ? AND owner_user_id = ?
                """,
                (run_id, owner_user_id),
            ).fetchone()
            return dict(row) if row else None

    def delete_run_for_user(self, run_id: str, owner_user_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM runs WHERE run_id = ? AND owner_user_id = ?", (run_id, owner_user_id))
            if cur.rowcount > 0:
                conn.execute("DELETE FROM proof_nodes WHERE run_id = ?", (run_id,))
                conn.execute("DELETE FROM llm_calls WHERE run_id = ? AND owner_user_id = ?", (run_id, owner_user_id))
                return True
            return False

    def wipe_all_user_data(self, user_id: str, delete_account: bool = False) -> None:
        """Destroys every run, proof node, LLM log, cached entry, vault secret, and 0700 sandbox directory of `user_id`."""
        with self._connect() as conn:
            run_ids = [
                str(r["run_id"])
                for r in conn.execute("SELECT run_id FROM runs WHERE owner_user_id = ?", (user_id,)).fetchall()
            ]
            for rid in run_ids:
                conn.execute("DELETE FROM proof_nodes WHERE run_id = ?", (rid,))
            conn.execute("DELETE FROM runs WHERE owner_user_id = ?", (user_id,))
            conn.execute("DELETE FROM llm_calls WHERE owner_user_id = ?", (user_id,))
            conn.execute("DELETE FROM user_vault WHERE user_id = ?", (user_id,))
            if delete_account:
                conn.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
        wipe_tenant_home(user_id)

    def upsert_proof_node(
        self,
        run_id: str,
        node_name: str,
        kind: str,
        status: str,
        axioms: str = "",
        lean_snippet: str = "",
    ) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO proof_nodes (run_id, node_name, kind, status, axioms, lean_snippet, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, node_name) DO UPDATE SET
                    kind = excluded.kind,
                    status = excluded.status,
                    axioms = excluded.axioms,
                    lean_snippet = excluded.lean_snippet,
                    updated_at = excluded.updated_at
                """,
                (run_id, node_name, kind, status, axioms, lean_snippet, now),
            )

    def record_llm_call(
        self,
        run_id: Optional[str],
        stage: str,
        resp: LLMResponse,
        owner_user_id: str = "local_cli",
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO llm_calls
                (run_id, owner_user_id, stage, tier, provider, model, prompt_tokens, completion_tokens, cached_tokens, cost_usd, latency_ms, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id or "",
                    owner_user_id,
                    stage,
                    resp.tier,
                    resp.provider,
                    resp.model,
                    resp.prompt_tokens,
                    resp.completion_tokens,
                    resp.cached_tokens,
                    resp.cost_usd,
                    resp.latency_ms,
                    time.time(),
                ),
            )

    def get_cached_response(self, cache_key: str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT response_text FROM response_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            return str(row["response_text"]) if row else None

    def put_cached_response(self, cache_key: str, provider: str, model: str, text: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO response_cache (cache_key, provider, model, response_text, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (cache_key, provider, model, text, time.time()),
            )

    def get_global_ledger_summary(self, owner_user_id: str = "local_cli") -> Dict[str, Any]:
        """Strictly scoped to `owner_user_id` so multi-tenant web users ONLY see their own metrics & runs."""
        with self._connect() as conn:
            run_row = conn.execute(
                """
                SELECT COUNT(*) AS total_runs,
                       COALESCE(SUM(requests_used), 0) AS total_requests,
                       COALESCE(SUM(cache_hits), 0) AS total_cache_hits,
                       COALESCE(SUM(total_tokens), 0) AS total_tokens,
                       COALESCE(SUM(cached_tokens), 0) AS total_cached_tokens,
                       COALESCE(SUM(cost_usd), 0.0) AS total_cost_usd,
                       COALESCE(SUM(zero_cost_closed), 0) AS total_zero_cost_closed
                FROM runs
                WHERE owner_user_id = ?
                """,
                (owner_user_id,),
            ).fetchone()
            by_prov = conn.execute(
                """
                SELECT provider, model, COUNT(*) AS calls,
                       SUM(prompt_tokens + completion_tokens) AS tokens,
                       SUM(cached_tokens) AS cached_tokens,
                       SUM(cost_usd) AS cost_usd
                FROM llm_calls
                WHERE owner_user_id = ?
                GROUP BY provider, model
                ORDER BY calls DESC
                """,
                (owner_user_id,),
            ).fetchall()
            recent = conn.execute(
                """
                SELECT run_id, conjecture_id, title, verdict, requests_used, zero_cost_closed, total_tokens, cost_usd, updated_at
                FROM runs
                WHERE owner_user_id = ?
                ORDER BY updated_at DESC
                LIMIT 15
                """,
                (owner_user_id,),
            ).fetchall()
            return {
                "totals": dict(run_row) if run_row else {},
                "by_provider": [dict(r) for r in by_prov],
                "recent_runs": [dict(r) for r in recent],
            }
