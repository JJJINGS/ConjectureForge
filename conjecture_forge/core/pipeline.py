"""5-Stage Frugal Open-Conjecture Pipeline (`ConjecturePipeline`)."""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from conjecture_forge.benchmarks.zw_sun import ConjectureItem, get_benchmark
from conjecture_forge.cas.explorer import CASExplorer, CASReport
from conjecture_forge.config import BudgetPolicy, ForgeConfig
from conjecture_forge.core.explainer import ProofExplainer
from conjecture_forge.core.prompts import (
    STATIC_SYSTEM_PROMPT,
    build_disproof_prompt,
    build_fused_formalize_and_cas_prompt,
    build_sketch_decomposition_prompt,
    build_sliced_repair_prompt,
)
from conjecture_forge.core.store import ProofStore
from conjecture_forge.lean.auditor import AuditResult, SpecAuditor
from conjecture_forge.lean.verifier import LeanVerifier, VerificationResult
from conjecture_forge.lean.workspace import LeanWorkspace
from conjecture_forge.lean.zero_cost import ZeroCostTacticEngine
from conjecture_forge.providers.clients import ProviderInvocationError
from conjecture_forge.providers.router import BudgetExceededError, FrugalModelRouter
from conjecture_forge.security import get_tenant_home, redact_secrets


@dataclass
class PipelineOutcome:
    run_id: str
    conjecture_id: str
    title: str
    verdict: str
    # Verdict enum:
    # - "PROVED_BY_LEAN_KERNEL"
    # - "DISPROVED_BY_LEAN_KERNEL"
    # - "PARTIAL_PROGRESS_WITH_BOUNDED_CERTIFICATE"
    # - "EXPLORED_NEEDS_LLM_FOR_PROOF"
    statement: str
    cas_report: Dict[str, Any]
    final_lean_code: str
    verification: Dict[str, Any]
    audit: Dict[str, Any]
    ledger: Dict[str, Any]
    lean_artifact_path: str
    report_path: str
    natural_language_proof: str = ""
    report_markdown: str = ""
    elapsed_ms: int = 0
    stage_logs: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ConjecturePipeline:
    """
    Executes the 5-stage frugal loop for open mathematical conjectures:
    Stage 1: Formalization & Specification Check (Fused with Stage 2 on custom inputs!)
    Stage 2: CAS Counterexample Hunter & Symbolic Pattern Discovery
    Stage 3: Strategic Proof Sketch & Lemma DAG Decomposition (`deep` tier)
    Stage 4: Frugal Tiered Verification (`L0` 0-token sweep -> `L1` fast repair -> `L2` deep escalation)
    Stage 5: `#print axioms` Kernel Audit + Certified Bounded Horizon Fallback + Research Report
    """

    def __init__(
        self,
        cfg: Optional[ForgeConfig] = None,
        workspace_root: Optional[Path] = None,
        override_provider: Optional[str] = None,
        override_budget: Optional[BudgetPolicy] = None,
        on_event: Optional[Callable[[str, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        self.project_dir = workspace_root or Path(__file__).resolve().parents[2]
        self.cfg = cfg or ForgeConfig.load(self.project_dir)
        self.store = ProofStore()
        self.lean_ws = LeanWorkspace(self.project_dir / "lean_workspace")
        self.verifier = LeanVerifier(self.lean_ws, timeout_sec=self.cfg.lean_timeout_sec)
        self.zero_cost = ZeroCostTacticEngine(self.verifier)
        self.auditor = SpecAuditor(self.verifier)
        self.cas = CASExplorer(timeout_sec=self.cfg.cas_timeout_sec)
        self.explainer = ProofExplainer()
        self.override_provider = override_provider
        self.override_budget = override_budget
        self.on_event = on_event
        self.cancel_event = cancel_event

    def _emit(self, logs: List[str], stage: str, msg: str) -> None:
        safe_msg = redact_secrets(msg, self.cfg.api_keys.values())
        entry = f"[{stage}] {safe_msg}"
        logs.append(entry)
        if self.on_event:
            self.on_event(stage, safe_msg)

    def solve(self, target: str) -> PipelineOutcome:
        run_id = f"run_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        bench: Optional[ConjectureItem] = get_benchmark(target)
        conjecture_id = bench.id if bench else f"custom_{uuid.uuid4().hex[:6]}"
        title = bench.title if bench else (target.strip()[:64] + ("..." if len(target.strip()) > 64 else ""))
        statement = bench.statement if bench else target.strip()

        router = FrugalModelRouter(
            cfg=self.cfg,
            store=self.store,
            run_id=run_id,
            override_provider=self.override_provider,
            override_budget=self.override_budget,
            cancel_event=self.cancel_event,
        )
        owner_id = self.cfg.tenant_user_id or "local_cli"
        deep_spec, deep_model = router.resolve_tier("deep")
        fast_spec, fast_model = router.resolve_tier("fast")
        prov_summary = f"deep={deep_spec.name}:{deep_model or 'default'} | fast={fast_spec.name}:{fast_model or 'default'}"
        self.store.create_run(run_id, conjecture_id, title, prov_summary, owner_user_id=owner_id)

        logs: List[str] = []
        self._emit(logs, "INIT", f"Target: {title} | Routing: {prov_summary}")

        lean_skeleton = ""
        cas_script = ""

        # =====================================================================
        # STAGE 1 & STAGE 2: Formalization + CAS Counterexample & Clue Hunting
        # =====================================================================
        if bench is not None:
            lean_skeleton = bench.lean_skeleton
            cas_script = bench.cas_script
            self._emit(logs, "STAGE 1", f"Loaded audited Lean 4 specification for `{bench.id}` (0 LLM requests used).")
        else:
            if router.is_offline:
                self._emit(
                    logs,
                    "STAGE 1",
                    "No LLM account/API key configured (`offline` mode). Configure Gemini Pro login (`cforge auth login gemini`) or an API key for custom natural-language formalization.",
                )
                return self._finalize_outcome(
                    run_id=run_id,
                    conjecture_id=conjecture_id,
                    title=title,
                    verdict="EXPLORED_NEEDS_LLM_FOR_PROOF",
                    statement=statement,
                    cas_report=CASReport("error", "Custom natural-language input requires an LLM provider"),
                    final_code="-- Configure an LLM provider (`cforge auth status`) to formalize arbitrary custom text.\n",
                    ver_res=VerificationResult(ok=False, has_sorry=False, axiom_clean=True),
                    audit_res=AuditResult(passed=False, issues=["Offline mode on custom unstructured prompt"]),
                    router=router,
                    logs=logs,
                    citation="Custom User Conjecture",
                )

            self._emit(logs, "STAGE 1+2", "Fusing Lean 4 formalization + SymPy CAS probe into 1 frugal request...")
            try:
                fused_resp = router.complete(
                    tier="deep",
                    stage="stage1_2_fused",
                    system_prompt=STATIC_SYSTEM_PROMPT,
                    user_prompt=build_fused_formalize_and_cas_prompt(statement, self.cfg.cas_default_bound),
                )
                lean_skeleton, cas_script = self._parse_fused_blocks(fused_resp.text)
                self._emit(
                    logs,
                    "STAGE 1+2",
                    f"Generated formal spec & CAS script ({fused_resp.total_tokens} tokens, cache={fused_resp.from_cache}).",
                )
            except (BudgetExceededError, ProviderInvocationError) as exc:
                self._emit(logs, "STAGE 1+2", f"Stopped during formalization: {exc}")
                return self._finalize_outcome(
                    run_id=run_id,
                    conjecture_id=conjecture_id,
                    title=title,
                    verdict="EXPLORED_NEEDS_LLM_FOR_PROOF",
                    statement=statement,
                    cas_report=CASReport("error", str(exc)),
                    final_code="-- Stopped during Stage 1+2 formalization (check API key / login / time limit).\n",
                    ver_res=VerificationResult(ok=False, has_sorry=False, axiom_clean=True),
                    audit_res=AuditResult(passed=False, issues=[str(exc)]),
                    router=router,
                    logs=logs,
                    citation="Custom User Conjecture",
                )

        # Run Stage 2 CAS Probe
        self._emit(logs, "STAGE 2", "Executing SymPy CAS counterexample & pattern discovery sandbox...")
        cas_report = self.cas.run_script(cas_script) if cas_script else CASReport("verified_up_to_bound", "Skipped CAS")
        self._emit(logs, "STAGE 2", f"CAS Result ({cas_report.elapsed_ms}ms): {cas_report.summary}")

        # =====================================================================
        # BRANCH A: Counterexample Discovered! Prove Negation in Lean 4 Kernel!
        # =====================================================================
        if cas_report.status == "counterexample_found" and cas_report.counterexample is not None:
            self._emit(
                logs,
                "DISPROOF",
                f"Counterexample found: {json.dumps(cas_report.counterexample, ensure_ascii=False)}. Synthesizing Lean 4 kernel disproof...",
            )
            disproof_code = ""
            if bench and bench.build_disproof_lean:
                disproof_code = bench.build_disproof_lean(cas_report.counterexample)
            elif not router.is_offline:
                try:
                    dresp = router.complete(
                        tier="deep",
                        stage="stage4_disproof",
                        system_prompt=STATIC_SYSTEM_PROMPT,
                        user_prompt=build_disproof_prompt(
                            statement,
                            lean_skeleton,
                            json.dumps(cas_report.counterexample, ensure_ascii=False),
                        ),
                    )
                    disproof_code = self.verifier.extract_lean_code(dresp.text)
                except BudgetExceededError as exc:
                    self._emit(logs, "BUDGET", str(exc))

            if disproof_code:
                sw = self.zero_cost.sweep(disproof_code)
                router.ledger.zero_cost_holes_closed += sw.holes_closed
                disproof_code = sw.updated_code
                ver = self.verifier.verify_code(disproof_code, check_axioms=True, tag="disproof")
                # Allow 1 fast repair if custom LLM disproof had a minor syntax issue
                if not ver.fully_proved and not router.is_offline and router.remaining_requests() > 0:
                    try:
                        rresp = router.complete(
                            tier="fast",
                            stage="stage4_disproof_repair",
                            system_prompt=STATIC_SYSTEM_PROMPT,
                            user_prompt=build_sliced_repair_prompt(
                                f"Disprove conjecture using counterexample {cas_report.counterexample}",
                                disproof_code,
                                ver.format_diagnostics_for_llm(disproof_code),
                                cas_report.to_prompt_brief(),
                            ),
                        )
                        disproof_code = self.verifier.extract_lean_code(rresp.text)
                        sw2 = self.zero_cost.sweep(disproof_code)
                        router.ledger.zero_cost_holes_closed += sw2.holes_closed
                        disproof_code = sw2.updated_code
                        ver = self.verifier.verify_code(disproof_code, check_axioms=True, tag="disproof_fix")
                    except (BudgetExceededError, ProviderInvocationError) as exc:
                        self._emit(logs, "REPAIR", str(exc))

                audit = self.auditor.static_audit(disproof_code, ver, require_no_sorry=True)
                if ver.fully_proved and audit.passed:
                    self._emit(
                        logs,
                        "STAGE 5",
                        f"Lean 4 Kernel CONFIRMED DISPROOF (`{ver.theorem_names[-1]}`) with axioms={ver.axioms_by_theorem}!",
                    )
                    return self._finalize_outcome(
                        run_id=run_id,
                        conjecture_id=conjecture_id,
                        title=title,
                        verdict="DISPROVED_BY_LEAN_KERNEL",
                        statement=statement,
                        cas_report=cas_report,
                        final_code=disproof_code,
                        ver_res=ver,
                        audit_res=audit,
                        router=router,
                        logs=logs,
                        citation=bench.citation if bench else "Custom Conjecture",
                        bench=bench,
                    )

        # =====================================================================
        # STAGE 3 & 4: Frugal L0 Zero-Cost Sweep -> Tiered L1/L2 Proof Search
        # =====================================================================
        working_code = lean_skeleton
        self._emit(logs, "STAGE 4 [L0]", "Running 0-token Lean 4 symbolic tactic sweep before touching LLM quota...")
        l0_initial = self.zero_cost.sweep(working_code)
        if l0_initial.holes_closed > 0:
            router.ledger.zero_cost_holes_closed += l0_initial.holes_closed
            working_code = l0_initial.updated_code
            self._emit(
                logs,
                "STAGE 4 [L0]",
                f"Closed {l0_initial.holes_closed}/{l0_initial.holes_found} `sorry` holes for 0 tokens via {l0_initial.closed_tactics}!",
            )

        ver = self.verifier.verify_code(working_code, check_axioms=True, tag="after_l0")
        audit = self.auditor.static_audit(working_code, ver, require_no_sorry=True)

        if ver.fully_proved and audit.passed:
            self._emit(logs, "STAGE 5", "Theorem completely proved by L0 Symbolic Engine + CAS with 0 LLM requests!")
            return self._finalize_outcome(
                run_id=run_id,
                conjecture_id=conjecture_id,
                title=title,
                verdict="PROVED_BY_LEAN_KERNEL",
                statement=statement,
                cas_report=cas_report,
                final_code=working_code,
                ver_res=ver,
                audit_res=audit,
                router=router,
                logs=logs,
                citation=bench.citation if bench else "Custom Conjecture",
            )

        # Tiered LLM Decomposition & Sliced Repair Loop (when online provider is configured)
        if not router.is_offline:
            try:
                self._emit(logs, "STAGE 3 [L2]", "Requesting strategic Lemma DAG sketch from `deep` model...")
                sketch_resp = router.complete(
                    tier="deep",
                    stage="stage3_sketch",
                    system_prompt=STATIC_SYSTEM_PROMPT,
                    user_prompt=build_sketch_decomposition_prompt(
                        statement, working_code, cas_report.to_prompt_brief()
                    ),
                )
                candidate = self.verifier.extract_lean_code(sketch_resp.text)
                if candidate:
                    working_code = candidate
                sw = self.zero_cost.sweep(working_code)
                if sw.holes_closed > 0:
                    router.ledger.zero_cost_holes_closed += sw.holes_closed
                    working_code = sw.updated_code
                    self._emit(
                        logs,
                        "STAGE 4 [L0]",
                        f"Closed {sw.holes_closed}/{sw.holes_found} sketch subgoals for 0 tokens!",
                    )
                ver = self.verifier.verify_code(working_code, check_axioms=True, tag="after_sketch")

                attempt = 0
                while not ver.fully_proved and router.remaining_requests() > 0 and attempt < 4:
                    attempt += 1
                    tier = "fast" if attempt <= 2 else "deep"
                    self._emit(
                        logs,
                        f"STAGE 4 [{'L1' if tier == 'fast' else 'L2'}]",
                        f"Sliced repair iteration {attempt} via `{tier}` tier ({router.remaining_requests()} requests left in budget)...",
                    )
                    rep_resp = router.complete(
                        tier=tier,
                        stage=f"stage4_repair_{attempt}",
                        system_prompt=STATIC_SYSTEM_PROMPT,
                        user_prompt=build_sliced_repair_prompt(
                            statement,
                            working_code,
                            ver.format_diagnostics_for_llm(working_code),
                            cas_report.to_prompt_brief(),
                        ),
                    )
                    cand = self.verifier.extract_lean_code(rep_resp.text)
                    if cand:
                        sw_iter = self.zero_cost.sweep(cand)
                        router.ledger.zero_cost_holes_closed += sw_iter.holes_closed
                        working_code = sw_iter.updated_code
                        ver = self.verifier.verify_code(working_code, check_axioms=True, tag=f"iter_{attempt}")
                        audit = self.auditor.static_audit(working_code, ver, require_no_sorry=True)
                        if ver.fully_proved and audit.passed:
                            break
                        if not audit.passed and ver.fully_proved:
                            self._emit(logs, "AUDIT", f"Rejected invalid proof attempt: {audit.issues}")
            except BudgetExceededError as exc:
                self._emit(logs, "BUDGET", str(exc))
            except ProviderInvocationError as exc:
                self._emit(logs, "PROVIDER", f"LLM call skipped/stopped: {exc}")

        audit = self.auditor.static_audit(working_code, ver, require_no_sorry=True)
        if ver.fully_proved and audit.passed:
            self._emit(logs, "STAGE 5", f"Full Lean 4 Kernel Proof Verified! Axioms: {ver.axioms_by_theorem}")
            return self._finalize_outcome(
                run_id=run_id,
                conjecture_id=conjecture_id,
                title=title,
                verdict="PROVED_BY_LEAN_KERNEL",
                statement=statement,
                cas_report=cas_report,
                final_code=working_code,
                ver_res=ver,
                audit_res=audit,
                router=router,
                logs=logs,
                citation=bench.citation if bench else "Custom Conjecture",
            )

        # =====================================================================
        # CERTIFIED PARTIAL PROGRESS FOR OPEN CONJECTURES (Bounded Horizon Proof)
        # =====================================================================
        if bench and bench.build_partial_certificate_lean:
            bound_n = min(self.cfg.bounded_certificate_n, 60)
            self._emit(
                logs,
                "STAGE 5 [CERT]",
                f"Open conjecture / budget boundary reached: generating machine-checked Lean 4 Bounded Horizon Certificate (n <= {bound_n}) + structural lemmas...",
            )
            cert_code = bench.build_partial_certificate_lean(bound_n)
            cert_ver = self.verifier.verify_code(cert_code, check_axioms=True, tag="bounded_cert")
            cert_audit = self.auditor.static_audit(cert_code, cert_ver, require_no_sorry=True)
            if cert_ver.fully_proved and cert_audit.passed:
                self._emit(
                    logs,
                    "STAGE 5 [CERT]",
                    f"Kernel-verified bounded theorem `{cert_ver.theorem_names[-1]}` (0 `sorry`, axioms={cert_ver.axioms_by_theorem})!",
                )
                return self._finalize_outcome(
                    run_id=run_id,
                    conjecture_id=conjecture_id,
                    title=title,
                    verdict="PARTIAL_PROGRESS_WITH_BOUNDED_CERTIFICATE",
                    statement=statement,
                    cas_report=cas_report,
                    final_code=cert_code,
                    ver_res=cert_ver,
                    audit_res=cert_audit,
                    router=router,
                    logs=logs,
                    citation=bench.citation,
                )

        return self._finalize_outcome(
            run_id=run_id,
            conjecture_id=conjecture_id,
            title=title,
            verdict="EXPLORED_NEEDS_LLM_FOR_PROOF",
            statement=statement,
            cas_report=cas_report,
            final_code=working_code,
            ver_res=ver,
            audit_res=audit,
            router=router,
            logs=logs,
            citation=bench.citation if bench else "Custom Conjecture",
        )

    def _finalize_outcome(
        self,
        run_id: str,
        conjecture_id: str,
        title: str,
        verdict: str,
        statement: str,
        cas_report: CASReport,
        final_code: str,
        ver_res: VerificationResult,
        audit_res: AuditResult,
        router: FrugalModelRouter,
        logs: List[str],
        citation: str,
        bench: Optional[ConjectureItem] = None,
    ) -> PipelineOutcome:
        clean_final_code = redact_secrets(final_code.strip(), self.cfg.api_keys.values()) + "\n"

        self._emit(logs, "STAGE 5 [NL]", "Synthesizing natural-language mathematical proof / disproof...")
        nl_proof = self.explainer.synthesize(
            statement=statement,
            verdict=verdict,
            final_lean_code=clean_final_code,
            cas_report=cas_report,
            ver_res=ver_res,
            router=router,
            bench=bench,
            bounded_n=min(self.cfg.bounded_certificate_n, 60),
        )
        nl_proof = redact_secrets(nl_proof, self.cfg.api_keys.values())

        if self.cfg.isolated_tenant_mode and self.cfg.tenant_user_id:
            # Multi-tenant Web isolation: write artifacts ONLY inside this user's 0700 private tenant directory!
            t_home = Path(self.cfg.tenant_home) if self.cfg.tenant_home else get_tenant_home(self.cfg.tenant_user_id)
            art_dir = t_home / "artifacts"
            art_dir.mkdir(parents=True, exist_ok=True)
            lean_path = art_dir / f"{run_id}_{conjecture_id}.lean"
            report_path = art_dir / f"{run_id}_{conjecture_id}_report.md"
            display_lean_path = Path(f"{conjecture_id}.lean")
            public_lean_ref = f"{conjecture_id}.lean"
            public_report_ref = f"{conjecture_id}_report.md"
        else:
            verified_dir = self.lean_ws.verified_dir()
            lean_path = verified_dir / f"{conjecture_id}.lean"
            reports_dir = self.project_dir / "reports"
            reports_dir.mkdir(parents=True, exist_ok=True)
            report_path = reports_dir / f"{conjecture_id}_report.md"
            try:
                display_lean_path = lean_path.relative_to(self.project_dir)
            except ValueError:
                display_lean_path = lean_path
            public_lean_ref = str(display_lean_path)
            public_report_ref = str(report_path.relative_to(self.project_dir))

        lean_path.write_text(clean_final_code, encoding="utf-8")

        for thm in ver_res.theorem_names:
            ax = ", ".join(ver_res.axioms_by_theorem.get(thm, [])) or "none (pure kernel reduction)"
            st = "proved" if (ver_res.fully_proved and audit_res.passed) else "open_hole"
            self.store.upsert_proof_node(run_id, thm, "theorem", st, ax, clean_final_code)

        raw_report_md = self._render_markdown_report(
            run_id=run_id,
            conjecture_id=conjecture_id,
            title=title,
            citation=citation,
            verdict=verdict,
            statement=statement,
            cas_report=cas_report,
            final_code=clean_final_code,
            ver_res=ver_res,
            audit_res=audit_res,
            router=router,
            lean_path=display_lean_path,
            nl_proof=nl_proof,
            logs=logs,
        )
        report_md = redact_secrets(raw_report_md, self.cfg.api_keys.values())
        report_path.write_text(report_md, encoding="utf-8")

        led = router.ledger
        elapsed_ms = int(router.elapsed_sec() * 1000)
        self.store.finish_run(
            run_id=run_id,
            status="completed",
            verdict=verdict,
            requests_used=led.requests_used,
            cache_hits=led.cache_hits,
            total_tokens=led.total_tokens,
            cached_tokens=led.cached_tokens,
            cost_usd=led.cost_usd,
            zero_cost_closed=led.zero_cost_holes_closed,
            lean_file=public_lean_ref,
            report_file=public_report_ref,
            lean_code_text=clean_final_code,
            report_md_text=report_md,
        )

        return PipelineOutcome(
            run_id=run_id,
            conjecture_id=conjecture_id,
            title=title,
            verdict=verdict,
            statement=statement,
            cas_report=cas_report.to_dict(),
            final_lean_code=clean_final_code,
            verification=ver_res.to_dict(),
            audit=asdict(audit_res),
            ledger=asdict(led),
            lean_artifact_path=public_lean_ref,
            report_path=public_report_ref,
            natural_language_proof=nl_proof,
            report_markdown=report_md,
            elapsed_ms=elapsed_ms,
            stage_logs=logs,
        )

    @staticmethod
    def _parse_fused_blocks(text: str) -> tuple[str, str]:
        lean_match = re.search(r"```lean4?\s*(.*?)```", text, flags=re.DOTALL)
        py_match = re.search(r"```python\s*(.*?)```", text, flags=re.DOTALL)
        lean_code = lean_match.group(1).strip() if lean_match else ""
        py_code = py_match.group(1).strip() if py_match else ""
        return lean_code, py_code

    @staticmethod
    def _render_markdown_report(
        run_id: str,
        conjecture_id: str,
        title: str,
        citation: str,
        verdict: str,
        statement: str,
        cas_report: CASReport,
        final_code: str,
        ver_res: VerificationResult,
        audit_res: AuditResult,
        router: FrugalModelRouter,
        lean_path: Path,
        nl_proof: str,
        logs: List[str],
    ) -> str:
        led = router.ledger
        axiom_lines = "\n".join(
            f"- `{thm}`: `{', '.join(axs) if axs else 'zero axioms (pure kernel)'}`"
            for thm, axs in ver_res.axioms_by_theorem.items()
        ) or "- None"
        clues_md = "\n".join(f"- {c}" for c in cas_report.clues) or "- None"
        logs_md = "\n".join(f"- {l}" for l in logs)

        return f"""# ConjectureForge Formal Research Report: {title}

- **Conjecture ID**: `{conjecture_id}`
- **Run ID**: `{run_id}`
- **Citation / Source**: {citation}
- **Final Verdict**: **`{verdict}`**
- **Verified Lean 4 Artifact**: `{lean_path}`

## 1. Problem Statement / 命题陈述
{statement}

## 2. Natural-Language Mathematical Proof or Disproof / 自然语言数学证明与证伪
{nl_proof}

## 3. Stage 2 CAS Exploration & Counterexample Hunt / 计算机代数探测
- **Status**: `{cas_report.status}`
- **Summary**: {cas_report.summary}
- **Range Tested**: `{cas_report.bound_tested}` (`{cas_report.checked_count}` cases, `{cas_report.elapsed_ms} ms`)
- **Counterexample**: `{json.dumps(cas_report.counterexample, ensure_ascii=False) if cas_report.counterexample else 'None'}`

### Discovered Mathematical Clues
{clues_md}

## 4. Stage 5 Lean 4 Kernel & Axiom Audit (`#print axioms`)
- **Compilation Passed**: `{ver_res.ok}`
- **Zero `sorry` (`sorryAx`-free)**: `{not ver_res.has_sorry}`
- **Spec Auditor Passed**: `{audit_res.passed}` {f"(Issues: {audit_res.issues})" if audit_res.issues else ""}

### Kernel Axiom Footprint
{axiom_lines}

## 5. Verified Lean 4 Source Code
```lean
{final_code.strip()}
```

## 6. Frugal Quota & Cost Ledger
| Metric | Value |
| :--- | :--- |
| **LLM Requests Used** | `{led.requests_used} / {router.budget.max_requests}` |
| **Response Cache Hits (0 quota)** | `{led.cache_hits}` |
| **L0 Zero-Cost `sorry` Holes Closed** | `{led.zero_cost_holes_closed}` |
| **Total Tokens (Prompt + Completion)** | `{led.total_tokens}` (`{led.cached_tokens}` prefix-cached) |
| **Estimated API Spend (USD)** | `${led.cost_usd:.5f} / ${router.budget.max_cost_usd:.2f}` |
| **Wall-Clock Time** | `{router.elapsed_sec():.2f}s / {router.budget.max_time_sec}s` |

## 7. Execution Trace
{logs_md}
"""
