"""CAS Counterexample Hunter & Symbolic Pattern Explorer (Stage 2)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import textwrap
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class CASReport:
    status: str  # "counterexample_found" | "verified_up_to_bound" | "identity_confirmed" | "error"
    summary: str
    bound_tested: str = ""
    checked_count: int = 0
    counterexample: Optional[Dict[str, Any]] = None
    symbolic_verified: bool = False
    clues: List[str] = field(default_factory=list)
    witness_table: Dict[str, Any] = field(default_factory=dict)
    elapsed_ms: int = 0
    raw_stdout: str = ""
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_prompt_brief(self, max_chars: int = 1100) -> str:
        """Ultra-compact mathematical brief (<300 tokens) to save LLM input quota."""
        lines = [
            f"- CAS Status: {self.status} ({self.summary})",
        ]
        if self.bound_tested:
            lines.append(f"- Empirical Range Checked: {self.bound_tested} ({self.checked_count} cases)")
        if self.symbolic_verified:
            lines.append("- Symbolic Algebra Check (SymPy): EXACT IDENTITY CONFIRMED")
        if self.counterexample:
            lines.append(f"- Minimal Counterexample: {json.dumps(self.counterexample, ensure_ascii=False)}")
        for clue in self.clues[:6]:
            lines.append(f"- Clue: {clue}")
        if self.witness_table:
            preview_items = list(self.witness_table.items())[:8]
            lines.append(f"- Sample Witnesses: {json.dumps(dict(preview_items), ensure_ascii=False)}")
        brief = "\n".join(lines)
        return brief[:max_chars]


CAS_PRELUDE = r'''
import json
import math
import itertools
from fractions import Fraction
import sympy as sp

def is_prime(n: int) -> bool:
    return bool(n >= 2 and sp.isprime(int(n)))

def primes_up_to(limit: int):
    return list(sp.primerange(2, int(limit) + 1))

def is_square(n: int) -> bool:
    if n < 0:
        return False
    r = math.isqrt(int(n))
    return r * r == n

def polygonal(m: int, x: int) -> int:
    return ((m - 2) * x * (x - 1)) // 2 + x

def legendre(a: int, p: int) -> int:
    a %= p
    if a == 0:
        return 0
    return 1 if pow(a, (p - 1) // 2, p) == 1 else -1

def jacobi(a: int, n: int) -> int:
    return int(sp.jacobi_symbol(int(a), int(n)))

def binom(n: int, k: int) -> int:
    if k < 0 or k > n:
        return 0
    return math.comb(int(n), int(k))

def bell_number(n: int) -> int:
    return int(sp.bell(int(n)))

def derangement(n: int) -> int:
    if n == 0:
        return 1
    if n == 1:
        return 0
    a, b = 1, 0
    for i in range(2, n + 1):
        a, b = b, (i - 1) * (a + b)
    return b

def emit_result(
    status: str,
    summary: str,
    bound_tested: str = "",
    checked_count: int = 0,
    counterexample=None,
    symbolic_verified: bool = False,
    clues=None,
    witness_table=None,
):
    payload = {
        "status": status,
        "summary": summary,
        "bound_tested": str(bound_tested),
        "checked_count": int(checked_count),
        "counterexample": counterexample,
        "symbolic_verified": bool(symbolic_verified),
        "clues": list(clues or []),
        "witness_table": dict(witness_table or {}),
    }
    print("<<<CAS_JSON_START>>>")
    print(json.dumps(payload, ensure_ascii=False))
    print("<<<CAS_JSON_END>>>")
'''


class CASExplorer:
    """Executes Python + SymPy number-theoretic probes safely with hard timeouts."""

    def __init__(self, timeout_sec: int = 15) -> None:
        self.timeout_sec = timeout_sec

    def run_script(self, script_code: str) -> CASReport:
        t0 = time.monotonic()
        clean_code = self._strip_code_fences(script_code)
        full_script = f"{CAS_PRELUDE}\n\n{clean_code}\n"

        with tempfile.NamedTemporaryFile("w", suffix="_cas_probe.py", delete=False, encoding="utf-8") as tf:
            tf.write(full_script)
            script_path = Path(tf.name)

        try:
            proc = subprocess.run(
                [sys.executable, str(script_path)],
                capture_output=True,
                text=True,
                timeout=self.timeout_sec,
            )
            elapsed = int((time.monotonic() - t0) * 1000)
            out = proc.stdout or ""
            err = proc.stderr or ""

            if "<<<CAS_JSON_START>>>" in out and "<<<CAS_JSON_END>>>" in out:
                raw_json = out.split("<<<CAS_JSON_START>>>", 1)[1].split("<<<CAS_JSON_END>>>", 1)[0].strip()
                data = json.loads(raw_json)
                return CASReport(
                    status=data.get("status", "verified_up_to_bound"),
                    summary=data.get("summary", ""),
                    bound_tested=data.get("bound_tested", ""),
                    checked_count=int(data.get("checked_count", 0)),
                    counterexample=data.get("counterexample"),
                    symbolic_verified=bool(data.get("symbolic_verified", False)),
                    clues=list(data.get("clues") or []),
                    witness_table=dict(data.get("witness_table") or {}),
                    elapsed_ms=elapsed,
                    raw_stdout=out[:2000],
                )

            if proc.returncode != 0:
                return CASReport(
                    status="error",
                    summary="CAS script raised an error",
                    elapsed_ms=elapsed,
                    raw_stdout=out[:1000],
                    error=err[:1000],
                )

            return CASReport(
                status="verified_up_to_bound",
                summary=out.strip()[:300] or "CAS script completed without structured payload",
                clues=[line.strip() for line in out.splitlines() if line.strip()][:5],
                elapsed_ms=elapsed,
                raw_stdout=out[:2000],
            )
        except subprocess.TimeoutExpired:
            return CASReport(
                status="error",
                summary=f"CAS probe timed out after {self.timeout_sec}s",
                elapsed_ms=int((time.monotonic() - t0) * 1000),
                error="TimeoutExpired",
            )
        except Exception as exc:
            return CASReport(
                status="error",
                summary=f"CAS probe execution failed: {exc}",
                elapsed_ms=int((time.monotonic() - t0) * 1000),
                error=str(exc),
            )
        finally:
            try:
                script_path.unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _strip_code_fences(code: str) -> str:
        s = textwrap.dedent(code).strip()
        if "```python" in s:
            s = s.split("```python", 1)[1].split("```", 1)[0].strip()
        elif s.startswith("```"):
            s = s.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        return s
