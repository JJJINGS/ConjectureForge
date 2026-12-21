"""Lean 4 Workspace, Verifier, Zero-Cost Tactic Engine & Spec Auditor."""

from conjecture_forge.lean.auditor import AuditResult, SpecAuditor
from conjecture_forge.lean.verifier import LeanDiagnostic, LeanVerifier, VerificationResult
from conjecture_forge.lean.workspace import LeanWorkspace
from conjecture_forge.lean.zero_cost import ZeroCostSweepResult, ZeroCostTacticEngine

__all__ = [
    "LeanWorkspace",
    "LeanDiagnostic",
    "LeanVerifier",
    "VerificationResult",
    "ZeroCostSweepResult",
    "ZeroCostTacticEngine",
    "AuditResult",
    "SpecAuditor",
]
