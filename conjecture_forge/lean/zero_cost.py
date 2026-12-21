"""L0 Zero-Cost Symbolic Tactic Engine (closes `sorry` holes for 0 LLM tokens & 0 quota)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Tuple

from conjecture_forge.lean.verifier import LeanVerifier


COMBINED_FIRST_TACTIC = (
    "first | rfl | decide | trivial | omega | forge_ring | simp | simp_all "
    "| (intros; rfl) | (intros; omega) | (intros; forge_ring) | (intros; decide)"
)

DEFAULT_L0_TACTICS: Tuple[str, ...] = (
    "rfl",
    "decide",
    "trivial",
    "omega",
    "forge_ring",
    "simp",
    "simp_all",
    "intros; omega",
    "intros; forge_ring",
    "intros; decide",
)


@dataclass
class ZeroCostSweepResult:
    original_code: str
    updated_code: str
    holes_found: int
    holes_closed: int
    closed_tactics: List[str] = field(default_factory=list)


class ZeroCostTacticEngine:
    """
    Closes standalone `sorry` placeholders using fast Lean 4 tactics for 0 LLM tokens.
    Uses a 1-shot `first | ...` batch check across all holes first (~10x faster), falling back
    to per-hole 1-shot `first | ...` checks when only a subset of holes are L0-solvable.
    """

    def __init__(self, verifier: LeanVerifier, tactics: Tuple[str, ...] = DEFAULT_L0_TACTICS) -> None:
        self.verifier = verifier
        self.tactics = tactics

    @staticmethod
    def find_sorry_spans(code: str) -> List[Tuple[int, int]]:
        """Finds `(start, end)` character offsets of real `sorry` tokens outside comments."""
        masked = list(code)
        for m in re.finditer(r"/-.*?-/", code, flags=re.DOTALL):
            for i in range(m.start(), m.end()):
                if masked[i] != "\n":
                    masked[i] = " "
        masked_str = "".join(masked)
        for m in re.finditer(r"--[^\n]*", masked_str):
            for i in range(m.start(), m.end()):
                masked[i] = " "
        masked_clean = "".join(masked)
        return [(m.start(), m.end()) for m in re.finditer(r"\bsorry\b", masked_clean)]

    @staticmethod
    def _format_replacement(prefix: str, tac: str) -> str:
        preceding = prefix.rstrip()
        if preceding.endswith(":="):
            return f"by\n  {tac}"
        return f"({tac})" if ("|" in tac or ";" in tac) else tac

    def sweep(self, code: str) -> ZeroCostSweepResult:
        clean_code = self.verifier.extract_lean_code(code)
        spans = self.find_sorry_spans(clean_code)
        if not spans:
            return ZeroCostSweepResult(clean_code, clean_code, 0, 0)

        baseline = self.verifier.verify_code(clean_code, check_axioms=False, tag="l0_base")
        if not baseline.ok:
            return ZeroCostSweepResult(clean_code, clean_code, len(spans), 0)

        # Fast Path: Attempt closing ALL holes in one single Lean 4 invocation!
        batch_code = clean_code
        for start, end in reversed(spans):
            rep = self._format_replacement(batch_code[:start], COMBINED_FIRST_TACTIC)
            batch_code = batch_code[:start] + rep + batch_code[end:]

        batch_res = self.verifier.verify_code(batch_code, check_axioms=True, tag="l0_batch")
        if batch_res.ok and batch_res.axiom_clean and not batch_res.has_sorry:
            return ZeroCostSweepResult(
                original_code=clean_code,
                updated_code=batch_code,
                holes_found=len(spans),
                holes_closed=len(spans),
                closed_tactics=["L0:auto"] * len(spans),
            )

        # Partial Path: Close whichever subset of holes are L0-solvable (1 Lean call per hole!)
        working = clean_code
        closed = 0
        used_tactics: List[str] = []

        for idx in range(len(spans) - 1, -1, -1):
            cur_spans = self.find_sorry_spans(working)
            if idx >= len(cur_spans):
                continue
            start, end = cur_spans[idx]
            prefix = working[:start]
            suffix = working[end:]
            rep = self._format_replacement(prefix, COMBINED_FIRST_TACTIC)
            candidate = prefix + rep + suffix
            res = self.verifier.verify_code(candidate, check_axioms=True, tag="l0_hole")
            if res.ok and res.axiom_clean and len(self.find_sorry_spans(candidate)) < len(cur_spans):
                working = candidate
                closed += 1
                used_tactics.append("L0:auto")

        return ZeroCostSweepResult(
            original_code=clean_code,
            updated_code=working,
            holes_found=len(spans),
            holes_closed=closed,
            closed_tactics=used_tactics,
        )
