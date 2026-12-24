# ConjectureForge Formal Research Report: 孙智伟二次型行列式整除恒等式 D₃(c, d) = -4cd

- **Conjecture ID**: `sun_det_quadratic_3x3`
- **Run ID**: `run_1798120625_414ab6`
- **Citation / Source**: Z.-W. Sun, On some determinants with Legendre symbol entries, J. Number Theory / arXiv:1308.2900
- **Final Verdict**: **`PROVED_BY_LEAN_KERNEL`**
- **Verified Lean 4 Artifact**: `lean_workspace/Verified/sun_det_quadratic_3x3.lean`

## 1. Problem Statement
对于任意整数 c, d ∈ ℤ，定义 3×3 二次型矩阵 M_{i,j} = i^2 + c·i·j + d·j^2 (0 ≤ i, j ≤ 2)。证明其行列式恒满足 det(M) = -4·c·d，因此对任意整数 c, d 恒有 det(M) ≡ 0 (mod 4)。

## 2. Stage 2 CAS Exploration & Counterexample Hunt
- **Status**: `identity_confirmed`
- **Summary**: Exact symbolic 3x3 determinant computed: det(M) = -4*c*d
- **Range Tested**: `All c, d in Z (exact symbolic expansion)` (`1` cases, `681 ms`)
- **Counterexample**: `None`

### Discovered Mathematical Clues
- Exact polynomial expansion: det(M_3) = -4*c*d = -4*c*d
- Since -4*c*d = 4 * (-c*d), det(M_3) is unconditionally divisible by 4 for all integers c, d.
- Can be proved in Lean 4 by unfolding `det3` and normalizing integer polynomials (`forge_ring`).

## 3. Stage 5 Lean 4 Kernel & Axiom Audit (`#print axioms`)
- **Compilation Passed**: `True`
- **Zero `sorry` (`sorryAx`-free)**: `True`
- **Spec Auditor Passed**: `True` 

### Kernel Axiom Footprint
- `sun_det3_closed_form`: `propext, Quot.sound`
- `sun_det3_divisible_by_4`: `propext, Quot.sound`

## 4. Verified Lean 4 Source Code
```lean
import ConjectureForge.Prelude
open ConjectureForge

lemma sun_det3_closed_form (c d : Int) :
    det3 (fun i j => (i : Int) * (i : Int) + c * (i : Int) * (j : Int) + d * (j : Int) * (j : Int))
      = -4 * c * d := by
  (first | rfl | decide | trivial | omega | forge_ring | simp | simp_all | (intros; rfl) | (intros; omega) | (intros; forge_ring) | (intros; decide))

theorem sun_det3_divisible_by_4 (c d : Int) :
    ModEq 4
      (det3 (fun i j => (i : Int) * (i : Int) + c * (i : Int) * (j : Int) + d * (j : Int) * (j : Int)))
      0 := by
  rw [sun_det3_closed_form]
  forge_ring
```

## 5. Frugal Quota & Cost Ledger
| Metric | Value |
| :--- | :--- |
| **LLM Requests Used** | `0 / 8` |
| **Response Cache Hits (0 quota)** | `0` |
| **L0 Zero-Cost `sorry` Holes Closed** | `1` |
| **Total Tokens (Prompt + Completion)** | `0` (`0` prefix-cached) |
| **Estimated API Spend (USD)** | `$0.00000 / $0.50` |
| **Wall-Clock Time** | `3.88s / 180s` |

## 6. Execution Trace
- [INIT] Target: 孙智伟二次型行列式整除恒等式 D₃(c, d) = -4cd | Routing: deep=offline:symbolic-engine | fast=offline:symbolic-engine
- [STAGE 1] Loaded audited Lean 4 specification for `sun_det_quadratic_3x3` (0 LLM requests used).
- [STAGE 2] Executing SymPy CAS counterexample & pattern discovery sandbox...
- [STAGE 2] CAS Result (681ms): Exact symbolic 3x3 determinant computed: det(M) = -4*c*d
- [STAGE 4 [L0]] Running 0-token Lean 4 symbolic tactic sweep before touching LLM quota...
- [STAGE 4 [L0]] Closed 1/1 `sorry` holes for 0 tokens via ['L0:auto']!
- [STAGE 5] Theorem completely proved by L0 Symbolic Engine + CAS with 0 LLM requests!
