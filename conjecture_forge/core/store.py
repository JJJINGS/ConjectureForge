"""SQLite persistence for Proof DAGs, LLM Response Caching, and Quota/Cost Ledgers."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from conjecture_forge.config import ForgeConfig
from conjecture_forge.providers.clients import LLMResponse


class ProofStore:
    """Thread-safe local SQLite store backing checkpoint resume, caching, and quota ledgers."""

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
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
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

    def create_run(self, run_id: str, conjecture_id: str, title: str, provider_summary: str) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO runs
                (run_id, conjecture_id, title, status, provider_summary, created_at, updated_at)
                VALUES (?, ?, ?, 'running', ?, ?, ?)
                """,
                (run_id, conjecture_id, title, provider_summary, now, now),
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
    ) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE runs
                SET status = ?, verdict = ?, requests_used = ?, cache_hits = ?,
                    total_tokens = ?, cached_tokens = ?, cost_usd = ?,
                    zero_cost_closed = ?, lean_file = ?, report_file = ?, updated_at = ?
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
                    now,
                    run_id,
                ),
            )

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

    def list_proof_nodes(self, run_id: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT node_name, kind, status, axioms FROM proof_nodes WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def record_llm_call(self, run_id: Optional[str], stage: str, resp: LLMResponse) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO llm_calls
                (run_id, stage, tier, provider, model, prompt_tokens, completion_tokens, cached_tokens, cost_usd, latency_ms, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id or "",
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

    def get_global_ledger_summary(self) -> Dict[str, Any]:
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
                """
            ).fetchone()
            by_prov = conn.execute(
                """
                SELECT provider, model, COUNT(*) AS calls,
                       SUM(prompt_tokens + completion_tokens) AS tokens,
                       SUM(cached_tokens) AS cached_tokens,
                       SUM(cost_usd) AS cost_usd
                FROM llm_calls
                GROUP BY provider, model
                ORDER BY calls DESC
                """
            ).fetchall()
            recent = conn.execute(
                """
                SELECT run_id, conjecture_id, verdict, requests_used, zero_cost_closed, total_tokens, cost_usd, lean_file
                FROM runs
                ORDER BY updated_at DESC
                LIMIT 10
                """
            ).fetchall()
            return {
                "totals": dict(run_row) if run_row else {},
                "by_provider": [dict(r) for r in by_prov],
                "recent_runs": [dict(r) for r in recent],
            }
