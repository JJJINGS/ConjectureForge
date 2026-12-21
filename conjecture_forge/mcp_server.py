"""Zero-Dependency Model Context Protocol (MCP) JSON-RPC 2.0 Server for ConjectureForge.

Works natively with:
- Google Gemini CLI (`gemini`, logged in with Google AI Pro / Gemini Pro)
- OpenAI Codex CLI (`codex`, logged in with ChatGPT Plus / Pro)
- Anthropic Claude Code (`claude`, logged in with Claude Pro / Max)
- Antigravity / Cursor / Windsurf / VS Code MCP hosts
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from conjecture_forge import __version__
from conjecture_forge.benchmarks.zw_sun import get_benchmark, list_benchmarks
from conjecture_forge.cas.explorer import CASExplorer
from conjecture_forge.config import ForgeConfig
from conjecture_forge.core.pipeline import ConjecturePipeline
from conjecture_forge.core.store import ProofStore
from conjecture_forge.lean.auditor import SpecAuditor
from conjecture_forge.lean.verifier import LeanVerifier
from conjecture_forge.lean.workspace import LeanWorkspace
from conjecture_forge.lean.zero_cost import ZeroCostTacticEngine


MCP_TOOLS = [
    {
        "name": "list_sun_conjectures",
        "description": "List built-in Zhi-Wei Sun conjectures, theorems, and counterexample benchmarks with citations and Lean skeletons.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "cas_explore",
        "description": (
            "Run a fast Python + SymPy number-theoretic counterexample search & pattern discovery probe BEFORE attempting a Lean proof. "
            "Preloaded helpers in scope: `sp` (sympy), `math`, `is_prime(n)`, `primes_up_to(N)`, `is_square(n)`, "
            "`polygonal(m, x)`, `legendre(a, p)`, `jacobi(a, n)`, `binom(n, k)`, `bell_number(n)`, `derangement(n)`, "
            "and `emit_result(status, summary, bound_tested, checked_count, counterexample, symbolic_verified, clues, witness_table)`."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "python_script": {
                    "type": "string",
                    "description": "Python exploration script calling `emit_result(...)`.",
                },
                "benchmark_id": {
                    "type": "string",
                    "description": "Optional built-in benchmark ID (if set without python_script, runs the benchmark's CAS probe).",
                },
            },
        },
    },
    {
        "name": "lean_verify_and_audit",
        "description": (
            "Verify Lean 4 (`v4.16.0`) code against the real Lean kernel, automatically run L0 zero-cost tactic sweeps "
            "(`rfl`, `decide`, `omega`, `forge_ring`, `simp`) to close routine `sorry` holes for 0 tokens, "
            "and run `#print axioms` anti-cheat auditing."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "lean_code": {
                    "type": "string",
                    "description": "Lean 4 source code (`import ConjectureForge.Prelude` recommended).",
                },
                "auto_fill_sorry": {
                    "type": "boolean",
                    "description": "Whether to sweep open `sorry` holes with L0 zero-cost tactics first (default true).",
                },
                "save_as": {
                    "type": "string",
                    "description": "Optional filename stem to save verified proof under `lean_workspace/Verified/<save_as>.lean`.",
                },
            },
            "required": ["lean_code"],
        },
    },
    {
        "name": "solve_conjecture",
        "description": "Run the full 5-stage ConjectureForge pipeline on a benchmark ID or custom conjecture text.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "Built-in Zhi-Wei Sun benchmark ID (e.g. `sun_1211_1588_conj1`) or natural-language conjecture.",
                }
            },
            "required": ["target"],
        },
    },
    {
        "name": "quota_ledger",
        "description": "Inspect cumulative request count, cache hits, zero-cost holes closed, and API spend.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]


class ConjectureForgeMCPServer:
    """Stdio MCP server supporting both JSONL and Content-Length framing."""

    def __init__(self, project_dir: Optional[Path] = None) -> None:
        self.project_dir = project_dir or Path(__file__).resolve().parents[1]
        self.cfg = ForgeConfig.load(self.project_dir)
        self.lean_ws = LeanWorkspace(self.project_dir / "lean_workspace")
        self.verifier = LeanVerifier(self.lean_ws, timeout_sec=self.cfg.lean_timeout_sec)
        self.zero_cost = ZeroCostTacticEngine(self.verifier)
        self.auditor = SpecAuditor(self.verifier)
        self.cas = CASExplorer(timeout_sec=self.cfg.cas_timeout_sec)
        self.store = ProofStore()
        self._use_content_length = False

    def handle_request(self, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        method = msg.get("method", "")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        # Notifications have no `id` and expect no response
        if req_id is None:
            return None

        try:
            if method == "initialize":
                client_proto = params.get("protocolVersion") or "2024-11-05"
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": client_proto,
                        "capabilities": {"tools": {}},
                        "serverInfo": {
                            "name": "conjecture-forge",
                            "version": __version__,
                        },
                    },
                }

            if method == "ping":
                return {"jsonrpc": "2.0", "id": req_id, "result": {}}

            if method == "tools/list":
                return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}

            if method == "tools/call":
                tname = params.get("name", "")
                targs = params.get("arguments") or {}
                payload = self._dispatch_tool(tname, targs)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(payload, indent=2, ensure_ascii=False),
                            }
                        ],
                        "isError": False,
                    },
                }

            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error executing {method}: {exc}"}],
                    "isError": True,
                },
            }

    def _dispatch_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name == "list_sun_conjectures":
            return {
                "benchmarks": [
                    {
                        "id": b.id,
                        "title": b.title,
                        "category": b.category,
                        "literature_status": b.literature_status,
                        "citation": b.citation,
                        "statement": b.statement,
                        "lean_skeleton": b.lean_skeleton,
                    }
                    for b in list_benchmarks()
                ]
            }

        if name == "cas_explore":
            script = args.get("python_script", "")
            bid = args.get("benchmark_id", "")
            if not script and bid:
                bench = get_benchmark(bid)
                if bench:
                    script = bench.cas_script
            if not script:
                return {"error": "Provide `python_script` or a valid `benchmark_id`."}
            return self.cas.run_script(script).to_dict()

        if name == "lean_verify_and_audit":
            code = args.get("lean_code", "")
            auto_fill = bool(args.get("auto_fill_sorry", True))
            save_as = str(args.get("save_as", "")).strip()

            holes_found = 0
            holes_closed = 0
            tactics_used = []
            if auto_fill:
                sw = self.zero_cost.sweep(code)
                code = sw.updated_code
                holes_found = sw.holes_found
                holes_closed = sw.holes_closed
                tactics_used = sw.closed_tactics

            ver = self.verifier.verify_code(code, check_axioms=True, tag="mcp")
            aud = self.auditor.static_audit(code, ver, require_no_sorry=True)

            saved_path = ""
            if save_as and ver.fully_proved and aud.passed:
                safe_stem = "".join(ch for ch in save_as if ch.isalnum() or ch in ("_", "-"))
                if safe_stem:
                    target = self.lean_ws.verified_dir() / f"{safe_stem}.lean"
                    target.write_text(code.strip() + "\n", encoding="utf-8")
                    saved_path = str(target)

            return {
                "fully_proved": ver.fully_proved and aud.passed,
                "zero_cost_sweep": {
                    "holes_found": holes_found,
                    "holes_closed": holes_closed,
                    "closed_tactics": tactics_used,
                },
                "updated_lean_code": code,
                "axioms_by_theorem": ver.axioms_by_theorem,
                "audit_passed": aud.passed,
                "audit_issues": aud.issues,
                "diagnostics": ver.format_diagnostics_for_llm(code) if not ver.ok else "OK",
                "saved_verified_file": saved_path,
            }

        if name == "solve_conjecture":
            pipe = ConjecturePipeline(cfg=self.cfg, workspace_root=self.project_dir)
            outcome = pipe.solve(str(args.get("target", "")))
            return outcome.to_dict()

        if name == "quota_ledger":
            return self.store.get_global_ledger_summary()

        raise ValueError(f"Unknown MCP tool: {name}")

    def serve_forever(self) -> None:
        stdin_buf = sys.stdin.buffer
        stdout_buf = sys.stdout.buffer

        while True:
            first_line = stdin_buf.readline()
            if not first_line:
                break
            stripped = first_line.strip()
            if not stripped:
                continue

            if stripped.lower().startswith(b"content-length:"):
                self._use_content_length = True
                length = int(stripped.split(b":", 1)[1].strip())
                # Consume blank header separator line(s)
                while True:
                    hdr = stdin_buf.readline()
                    if not hdr or hdr.strip() == b"":
                        break
                body = stdin_buf.read(length)
                msg = json.loads(body.decode("utf-8"))
            else:
                msg = json.loads(stripped.decode("utf-8"))

            resp = self.handle_request(msg)
            if resp is not None:
                encoded = json.dumps(resp, ensure_ascii=False).encode("utf-8")
                if self._use_content_length:
                    header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
                    stdout_buf.write(header + encoded)
                else:
                    stdout_buf.write(encoded + b"\n")
                stdout_buf.flush()
