"""Prefix-Cache-Aligned Frugal Prompts for ConjectureForge."""

from __future__ import annotations

# Byte-identical static prefix across ALL calls to maximize prompt-cache hits
# on Google Gemini, DeepSeek, Anthropic Claude, and OpenAI!
STATIC_SYSTEM_PROMPT = """You are ConjectureForge, a frugal formal-mathematics & number-theory research engine targeting Lean 4 (v4.16.0).
Always obey these strict rules:
1. NEVER declare `axiom`, `unsafe`, `@[implemented_by]`, or `@[extern]`.
2. NEVER trivialize a conjecture statement (e.g. changing bounds, adding vacuous hypotheses, or proving `True`).
3. Prefer `import ConjectureForge.Prelude` and `open ConjectureForge`, which provides:
   - `isPrimeBool (n : Nat) : Bool`, `PrimeNat (n : Nat) : Prop` (`isPrimeBool n = true`, decidable via `decide`)
   - `isSquareNatBool (n : Nat) : Bool`, `IsSquareNat (n : Nat) : Prop`, `IsSquareInt (z : Int) : Prop`
   - `triangular (x : Nat) : Nat`, `polygonal (m x : Int) : Int`, `binom (n k : Nat) : Nat`, `finSum (n : Nat) (f : Nat → Int) : Int`
   - `ModEq (m a b : Int) : Prop` (`(a - b) % m = 0`), `det3`, `det4`
   - `existsLeBool`, `existsLeBool_true_iff`, `existsLeBool_false_iff`, `forallSpanBool`, `forallSpanBool_true_iff`
   - `lemma` macro and `forge_ring` tactic (normalizes polynomial/determinant identities over `Nat` and `Int` + `omega`).
4. Keep outputs concise and strictly formatted inside fenced blocks (`lean` or `python`) to conserve quota."""


def build_fused_formalize_and_cas_prompt(conjecture_text: str, cas_bound: int = 1000) -> str:
    """Fuses Stage 1 (Lean 4 formalization) + Stage 2 (SymPy CAS probe) into 1 single request!"""
    return f"""Analyze the following mathematical problem/conjecture and output TWO fenced code blocks in a single response:

Problem / Conjecture:
{conjecture_text}

Required Output Block 1 (`lean`):
- A faithful Lean 4 (`v4.16.0`) formalization starting with `import ConjectureForge.Prelude` and `open ConjectureForge`.
- Use `sorry` for the proof body for now. Ensure quantifiers and domain bounds (`1 ≤ n`, `PrimeNat p`, etc.) match the problem 100%.

Required Output Block 2 (`python`):
- A fast computational exploration & counterexample search script (up to bound ~{cas_bound}).
- Helper functions ALREADY imported in scope: `sp` (sympy), `math`, `is_prime(n)`, `primes_up_to(N)`, `is_square(n)`, `polygonal(m, x)`, `legendre(a, p)`, `jacobi(a, n)`, `binom(n, k)`, `bell_number(n)`, `derangement(n)`, and `emit_result(status, summary, bound_tested, checked_count, counterexample, symbolic_verified, clues, witness_table)`.
- MUST end by calling `emit_result(...)` with `status` in `{{"counterexample_found", "identity_confirmed", "verified_up_to_bound"}}`.
"""


def build_sketch_decomposition_prompt(conjecture_text: str, lean_skeleton: str, cas_brief: str) -> str:
    return f"""Decompose and prove (or build modular `lemma` subgoals for) this Lean 4 conjecture using the CAS mathematical clues below.

Conjecture:
{conjecture_text}

CAS Empirical & Symbolic Clues:
{cas_brief}

Target Lean 4 Skeleton:
```lean
{lean_skeleton}
```

Instructions:
- Keep the target `theorem` signature EXACTLY unchanged.
- Decompose non-trivial steps into clean helper `lemma`s before the main `theorem`.
- Use `forge_ring`, `omega`, `decide`, `simp`, or `induction` where directly applicable; leave genuinely hard sub-lemmas as `sorry` so our L0 zero-cost tactic engine can sweep routine holes automatically.
- Output ONLY one ```lean ... ``` block."""


def build_sliced_repair_prompt(
    conjecture_text: str,
    current_code: str,
    diagnostics_slice: str,
    cas_brief: str,
) -> str:
    return f"""Fix the remaining Lean 4 (`v4.16.0`) errors or `sorry` holes below without altering the main theorem statement.

Conjecture:
{conjecture_text}

CAS Clues:
{cas_brief}

Current Lean 4 Code:
```lean
{current_code}
```

Lean 4 Compiler Diagnostics (Sliced):
{diagnostics_slice}

Instructions:
- Do NOT use Mathlib-only tactics (`ring`, `linarith`, `norm_num`, `rcases`); use `forge_ring`, `omega`, `decide`, `simp`, `let ⟨a, b⟩ := ...`, `induction`, `rw`, `exact`.
- Output ONLY the complete corrected ```lean ... ``` block."""


def build_disproof_prompt(conjecture_text: str, lean_skeleton: str, counterexample_json: str) -> str:
    return f"""CAS discovered an explicit counterexample to this conjecture! Write a complete, `sorry`-free Lean 4 (`v4.16.0`) disproof (`theorem ..._disproved : ¬ (...)`).

Conjecture:
{conjecture_text}

Original Skeleton:
```lean
{lean_skeleton}
```

Counterexample Witness from CAS:
{counterexample_json}

Instructions:
- Start with `import ConjectureForge.Prelude` and `open ConjectureForge`.
- Instantiate the universal quantifier at the counterexample witness and discharge finite checks with `decide` / `omega` / `existsLeBool_false_iff`.
- Output ONLY one complete ```lean ... ``` block with zero `sorry`."""


def build_nl_explanation_prompt(
    conjecture_text: str,
    verdict: str,
    verified_lean_code: str,
    cas_brief: str,
    prefer_zh: bool = True,
) -> str:
    lang_rule = (
        "Write in clear, rigorous academic Chinese (中文数学论文风格) with standard LaTeX math (`$...$` and `$$...$$`)."
        if prefer_zh
        else "Write in clear, rigorous academic English with standard LaTeX math (`$...$` and `$$...$$`)."
    )
    return f"""Translate the following machine-verified Lean 4 result and CAS findings into a rigorous, self-contained **Natural-Language Mathematical Proof or Disproof**.

Problem / Conjecture:
{conjecture_text}

Verified Verdict: {verdict}

CAS Findings:
{cas_brief}

Kernel-Verified Lean 4 Code:
```lean
{verified_lean_code}
```

Requirements:
1. {lang_rule}
2. Explain the **pure mathematics** step by step (definitions, lemmas, algebraic identities, induction, or explicit counterexample verification with prime factorizations). Do NOT merely describe Lean syntax/tactics (`omega`, `decide`); explain WHY each mathematical step holds.
3. If `DISPROVED_BY_LEAN_KERNEL`, explicitly state the counterexample witness, verify every case/bound arithmetically, and conclude why the universal claim is false.
4. Keep it concise (150–400 words) and end a complete proof or disproof with `$\\blacksquare$`."""
