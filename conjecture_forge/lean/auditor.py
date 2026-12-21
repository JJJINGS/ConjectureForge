"""Specification Fidelity & Anti-Cheat Auditor (`SpecAuditor`)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

from conjecture_forge.lean.verifier import LeanVerifier, VerificationResult


FORBIDDEN_PATTERNS = (
    (r"^\s*axiom\s+", "Custom `axiom` declarations are strictly forbidden."),
    (r"^\s*unsafe\s+", "`unsafe` declarations are forbidden."),
    (r"@\[\s*implemented_by", "`@[implemented_by]` kernel bypass attributes are forbidden."),
    (r"@\[\s*extern", "`@[extern]` FFI attributes are forbidden."),
    (r"debug\.sorry", "Hidden `debug.sorry` usage is forbidden."),
)


@dataclass
class AuditResult:
    passed: bool
    issues: List[str] = field(default_factory=list)
    back_translation: str = ""


class SpecAuditor:
    """
    Prevents the classic AI-formalization failure modes highlighted by mathematicians:
    1. Custom axioms, FFI attributes, or hidden `sorryAx`.
    2. Vacuous / trivialized statements (e.g. proving `: True` or injecting `False → ...`).
    3. Optional 1-call LLM round-trip back-translation audit against the original conjecture.
    """

    def __init__(self, verifier: LeanVerifier) -> None:
        self.verifier = verifier

    def static_audit(
        self,
        code: str,
        verification: Optional[VerificationResult] = None,
        require_no_sorry: bool = True,
    ) -> AuditResult:
        clean = self.verifier.extract_lean_code(code)
        stripped = self.verifier._strip_comments(clean)
        issues: List[str] = []

        for pat, msg in FORBIDDEN_PATTERNS:
            if re.search(pat, stripped, flags=re.MULTILINE):
                issues.append(msg)

        theorems = self.verifier.extract_theorem_names(stripped)
        if not theorems:
            issues.append("No `theorem` or `lemma` declaration found in Lean code.")

        # Check against trivial `: True :=` conclusions (allowing typed parameters with `:` before final `: True :=`)
        if re.search(r"(?:theorem|lemma)\s+[A-Za-z0-9_']+[\s\S]*?:\s*True\s*:=", stripped):
            issues.append("Trivialized conclusion (`: True`) detected.")

        # Check against vacuous `False →` hypothesis injection
        if re.search(r":\s*False\s*→", stripped) or re.search(r"\(_?\s*:\s*False\)", stripped):
            issues.append("Vacuous `False` hypothesis detected in theorem statement.")

        ver = verification or self.verifier.verify_code(clean, check_axioms=True, tag="audit")
        if not ver.ok:
            issues.append(f"Lean kernel compilation failed with {len(ver.errors)} error(s).")
        if require_no_sorry and ver.has_sorry:
            issues.append("Declaration still depends on `sorry` (`sorryAx`).")
        if not ver.axiom_clean:
            issues.append(f"Non-standard axioms detected by `#print axioms`: {ver.illegal_axioms}")

        return AuditResult(passed=len(issues) == 0, issues=issues)
