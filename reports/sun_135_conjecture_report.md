# ConjectureForge Formal Research Report: 孙智伟 1-3-5 四平方和限制猜想 (arXiv:1701.05868)

- **Conjecture ID**: `sun_135_conjecture`
- **Run ID**: `run_1798120035_c631a4`
- **Citation / Source**: Z.-W. Sun, Refining Lagrange's four-square theorem, J. Number Theory 175 (2017) / arXiv:1701.05868
- **Final Verdict**: **`EXPLORED_NEEDS_LLM_FOR_PROOF`**
- **Verified Lean 4 Artifact**: `lean_workspace/Verified/sun_135_conjecture.lean`

## 1. Problem Statement
【孙智伟 1-3-5 定理/猜想】任意自然数 n ∈ ℕ 均可表为四个自然数的平方和 n = x^2 + y^2 + z^2 + w^2，且满足线性组合 x + 3y + 5z 恰好是一个完全平方数。

## 2. Stage 2 CAS Exploration & Counterexample Hunt
- **Status**: `verified_up_to_bound`
- **Summary**: Verified TRUE for all 0 <= n <= 400
- **Range Tested**: `0 <= n <= 400` (`401` cases, `627 ms`)
- **Counterexample**: `None`

### Discovered Mathematical Clues
- Key norm identity: 1^2 + 3^2 + 5^2 = 35.
- Original proof uses Lipschitz/Hurwitz quaternion arithmetic and ternary quadratic form 35*(n - w^2) - m^4.
- Requires multi-lemma quaternion & local-global ternary quadratic form infrastructure in Lean 4.

## 3. Stage 5 Lean 4 Kernel & Axiom Audit (`#print axioms`)
- **Compilation Passed**: `True`
- **Zero `sorry` (`sorryAx`-free)**: `False`
- **Spec Auditor Passed**: `False` (Issues: ['Declaration still depends on `sorry` (`sorryAx`).'])

### Kernel Axiom Footprint
- `sun_135_conjecture`: `sorryAx`

## 4. Verified Lean 4 Source Code
```lean
import ConjectureForge.Prelude
open ConjectureForge

theorem sun_135_conjecture :
    ∀ n : Nat, ∃ x y z w m : Nat,
      x * x + y * y + z * z + w * w = n ∧ x + 3 * y + 5 * z = m * m := by
  sorry
```

## 5. Frugal Quota & Cost Ledger
| Metric | Value |
| :--- | :--- |
| **LLM Requests Used** | `0 / 8` |
| **Response Cache Hits (0 quota)** | `0` |
| **L0 Zero-Cost `sorry` Holes Closed** | `0` |
| **Total Tokens (Prompt + Completion)** | `0` (`0` prefix-cached) |
| **Estimated API Spend (USD)** | `$0.00000 / $0.50` |
| **Wall-Clock Time** | `12.91s / 180s` |

## 6. Execution Trace
- [INIT] Target: 孙智伟 1-3-5 四平方和限制猜想 (arXiv:1701.05868) | Routing: deep=offline:symbolic-engine | fast=offline:symbolic-engine
- [STAGE 1] Loaded audited Lean 4 specification for `sun_135_conjecture` (0 LLM requests used).
- [STAGE 2] Executing SymPy CAS counterexample & pattern discovery sandbox...
- [STAGE 2] CAS Result (627ms): Verified TRUE for all 0 <= n <= 400
- [STAGE 4 [L0]] Running 0-token Lean 4 symbolic tactic sweep before touching LLM quota...
- [STAGE 5 [CERT]] Open conjecture / budget boundary reached: generating machine-checked Lean 4 Bounded Horizon Certificate (n <= 40) + structural lemmas...
