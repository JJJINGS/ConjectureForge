"""Lean 4 JSON Kernel Verifier & `#print axioms` Check Engine."""

from __future__ import annotations

import json
import re
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from conjecture_forge.lean.workspace import LeanWorkspace


STANDARD_ALLOWED_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
DECL_RE = re.compile(r"^\s*(?:private\s+|protected\s+)?(?:theorem|lemma)\s+([A-Za-z0-9_']+)", re.MULTILINE)


@dataclass
class LeanDiagnostic:
    severity: str  # "error" | "warning" | "information"
    line: int
    column: int
    message: str

    def to_compact_str(self) -> str:
        msg = self.message.strip()
        if len(msg) > 420:
            msg = msg[:420] + " ..."
        return f"L{self.line}:{self.column} [{self.severity}] {msg}"


@dataclass
class VerificationResult:
    ok: bool
    has_sorry: bool
    axiom_clean: bool
    theorem_names: List[str] = field(default_factory=list)
    axioms_by_theorem: Dict[str, List[str]] = field(default_factory=dict)
    illegal_axioms: Dict[str, List[str]] = field(default_factory=dict)
    errors: List[LeanDiagnostic] = field(default_factory=list)
    warnings: List[LeanDiagnostic] = field(default_factory=list)
    infos: List[LeanDiagnostic] = field(default_factory=list)
    elapsed_ms: int = 0
    checked_file: str = ""

    @property
    def fully_proved(self) -> bool:
        return bool(self.ok and not self.has_sorry and self.axiom_clean and len(self.theorem_names) > 0)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def format_diagnostics_for_llm(self, code: str, max_errors: int = 4) -> str:
        """Goal-slice error compression so LLM repair calls consume minimal input tokens."""
        lines = code.splitlines()
        out: List[str] = []
        for err in self.errors[:max_errors]:
            out.append(err.to_compact_str())
            idx = max(0, err.line - 1)
            lo = max(0, idx - 2)
            hi = min(len(lines), idx + 3)
            snippet = "\n".join(f"  {ln + 1:3d} | {lines[ln]}" for ln in range(lo, hi))
            out.append(snippet)
        if self.illegal_axioms:
            out.append(f"Illegal axioms detected: {self.illegal_axioms}")
        return "\n".join(out) if out else "No compilation errors (only open `sorry` holes remain)."


class LeanVerifier:
    """Runs `lake env lean --json` and inspects kernel axioms on all theorem/lemma declarations."""

    def __init__(self, workspace: Optional[LeanWorkspace] = None, timeout_sec: int = 30) -> None:
        self.workspace = workspace or LeanWorkspace()
        self.timeout_sec = timeout_sec

    @staticmethod
    def extract_lean_code(text: str) -> str:
        s = text.strip()
        if "```lean4" in s:
            return s.split("```lean4", 1)[1].split("```", 1)[0].strip()
        if "```lean" in s:
            return s.split("```lean", 1)[1].split("```", 1)[0].strip()
        if s.startswith("```"):
            return s.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        return s

    @staticmethod
    def extract_theorem_names(code: str) -> List[str]:
        seen: List[str] = []
        for m in DECL_RE.finditer(code):
            name = m.group(1)
            if name not in seen:
                seen.append(name)
        return seen

    def verify_code(self, code: str, check_axioms: bool = True, tag: str = "check") -> VerificationResult:
        t0 = time.monotonic()
        ok_build, build_msg = self.workspace.ensure_built()
        if not ok_build:
            return VerificationResult(
                ok=False,
                has_sorry=False,
                axiom_clean=False,
                errors=[LeanDiagnostic("error", 1, 0, f"Lean workspace build failed: {build_msg}")],
            )

        clean_code = self.extract_lean_code(code)
        theorems = self.extract_theorem_names(clean_code)

        # Append `#print axioms` probes on a temporary scratch file so original source stays untouched
        audit_lines = [clean_code, ""]
        if check_axioms and theorems:
            for thm in theorems:
                audit_lines.append(f"#print axioms {thm}")
        audit_source = "\n".join(audit_lines) + "\n"

        scratch_file = self.workspace.scratch_dir() / f"_{tag}_{uuid.uuid4().hex[:8]}.lean"
        scratch_file.write_text(audit_source, encoding="utf-8")

        try:
            cmd = [self.workspace.lake_bin, "env", self.workspace.lean_bin, "--json", str(scratch_file)]
            proc = subprocess.run(
                cmd,
                cwd=str(self.workspace.project_root),
                capture_output=True,
                text=True,
                timeout=self.timeout_sec,
            )
            elapsed = int((time.monotonic() - t0) * 1000)

            errors: List[LeanDiagnostic] = []
            warnings: List[LeanDiagnostic] = []
            infos: List[LeanDiagnostic] = []
            has_sorry = False
            axioms_by_thm: Dict[str, List[str]] = {}
            illegal_axioms: Dict[str, List[str]] = {}

            code_line_count = len(clean_code.splitlines())

            for raw_line in (proc.stdout or "").splitlines():
                raw_line = raw_line.strip()
                if not raw_line.startswith("{"):
                    continue
                try:
                    obj = json.loads(raw_line)
                except json.JSONDecodeError:
                    continue
                sev = obj.get("severity", "information")
                pos = obj.get("pos") or {}
                line_no = int(pos.get("line", 1))
                col_no = int(pos.get("column", 0))
                msg = str(obj.get("data", "")).strip()

                diag = LeanDiagnostic(sev, line_no, col_no, msg)
                if sev == "error":
                    # Ignore `#print axioms` error only if the theorem itself already failed to parse
                    if line_no <= code_line_count or not errors:
                        errors.append(diag)
                elif sev == "warning":
                    warnings.append(diag)
                    if "uses 'sorry'" in msg:
                        has_sorry = True
                else:
                    infos.append(diag)
                    self._parse_axiom_info(msg, axioms_by_thm)

            if proc.returncode != 0 and not errors:
                stderr_msg = (proc.stderr or proc.stdout or "Lean returned non-zero exit code").strip()
                errors.append(LeanDiagnostic("error", 1, 0, stderr_msg[:500]))

            for thm, ax_list in axioms_by_thm.items():
                if "sorryAx" in ax_list:
                    has_sorry = True
                bad = [a for a in ax_list if a not in STANDARD_ALLOWED_AXIOMS and a != "sorryAx"]
                if bad:
                    illegal_axioms[thm] = bad

            # Fallback regex check if code literally still contains standalone `sorry`
            if re.search(r"\bsorry\b", self._strip_comments(clean_code)):
                has_sorry = True

            ok = len(errors) == 0
            axiom_clean = len(illegal_axioms) == 0
            return VerificationResult(
                ok=ok,
                has_sorry=has_sorry,
                axiom_clean=axiom_clean,
                theorem_names=theorems,
                axioms_by_theorem=axioms_by_thm,
                illegal_axioms=illegal_axioms,
                errors=errors,
                warnings=warnings,
                infos=infos,
                elapsed_ms=elapsed,
                checked_file=str(scratch_file),
            )
        except subprocess.TimeoutExpired:
            return VerificationResult(
                ok=False,
                has_sorry=False,
                axiom_clean=False,
                theorem_names=theorems,
                errors=[LeanDiagnostic("error", 1, 0, f"Lean verification timed out after {self.timeout_sec}s")],
                elapsed_ms=int((time.monotonic() - t0) * 1000),
            )
        finally:
            try:
                scratch_file.unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _parse_axiom_info(msg: str, out: Dict[str, List[str]]) -> None:
        # Format A: "'thm' does not depend on any axioms"
        m_none = re.match(r"^'([^']+)'\s+does not depend on any axioms", msg)
        if m_none:
            out[m_none.group(1)] = []
            return
        # Format B: "'thm' depends on axioms: [propext, Classical.choice]"
        m_some = re.match(r"^'([^']+)'\s+depends on axioms:\s*\[([^\]]*)\]", msg)
        if m_some:
            thm = m_some.group(1)
            axioms = [x.strip() for x in m_some.group(2).split(",") if x.strip()]
            out[thm] = axioms

    @staticmethod
    def _strip_comments(code: str) -> str:
        s = re.sub(r"/-.*?-/", "", code, flags=re.DOTALL)
        s = re.sub(r"--[^\n]*", "", s)
        return s
