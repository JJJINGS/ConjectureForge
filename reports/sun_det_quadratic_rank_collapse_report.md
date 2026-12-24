# ConjectureForge Formal Research Report: 孙智伟二次型矩阵高阶秩坍缩定理 D₄(c, d) = 0

- **Conjecture ID**: `sun_det_quadratic_rank_collapse`
- **Run ID**: `run_1798122232_6e4f66`
- **Citation / Source**: Z.-W. Sun, arXiv:1308.2900 & Krachun-Petrov-Sun-Vsemirnov determinant rank factorization
- **Final Verdict**: **`PROVED_BY_LEAN_KERNEL`**
- **Verified Lean 4 Artifact**: `lean_workspace/Verified/sun_det_quadratic_rank_collapse.lean`

## 1. Problem Statement / 命题陈述
对于任意整数 c, d ∈ ℤ，考虑 4×4 二次型矩阵 M_{i,j} = i^2 + c·i·j + d·j^2 (0 ≤ i, j ≤ 3)。证明其行列式恒等于 0（揭示二次型多项式矩阵秩 ≤ 3 的代数机理）。

## 2. Natural-Language Mathematical Proof or Disproof / 自然语言数学证明与证伪
**证明概要（经 Lean 4 内核严格校验）：**

前置符号/数值检验：Symbolic 4x4 determinant simplifies identically to 0。

证明按如下引理链逐步推进：
1. **Lemma `sun_entry_00`**：确立形式化子结论 `(c d : Int) : sunQuadMat c d 0 0 = 0`；
2. **Lemma `sun_minor_023`**：确立形式化子结论 `(c d : Int) : det3MinorRows123 (sunQuadMat c d) 0 2 3 = -12 * c * d`；
3. **Lemma `sun_minor_013`**：确立形式化子结论 `(c d : Int) : det3MinorRows123 (sunQuadMat c d) 0 1 3 = -12 * c * d`；
4. **Lemma `sun_minor_012`**：确立形式化子结论 `(c d : Int) : det3MinorRows123 (sunQuadMat c d) 0 1 2 = -4 * c * d`；
5. **Theorem `sun_det4_quadratic_zero`**：确立形式化子结论 `(c d : Int) : det4 (sunQuadMat c d) = 0`；

上述全部推理步骤均已在 Lean 4 内核中闭合（零 `sorry`，仅依赖标准公理），故原命题严格成立。 $\blacksquare$

## 3. Stage 2 CAS Exploration & Counterexample Hunt / 计算机代数探测
- **Status**: `identity_confirmed`
- **Summary**: Symbolic 4x4 determinant simplifies identically to 0
- **Range Tested**: `All c, d in Z (symbolic rank factorization)` (`1` cases, `721 ms`)
- **Counterexample**: `None`

### Discovered Mathematical Clues
- M = U * V where U is 4x3 with rows [i^2, c*i, d] and V is 3x4 with cols [1, j, j^2]^T, so rank(M) <= 3 < 4.
- Direct polynomial expansion of `det4` vanishes identically via `forge_ring`.

## 4. Stage 5 Lean 4 Kernel & Axiom Audit (`#print axioms`)
- **Compilation Passed**: `True`
- **Zero `sorry` (`sorryAx`-free)**: `True`
- **Spec Auditor Passed**: `True` 

### Kernel Axiom Footprint
- `sun_entry_00`: `propext`
- `sun_minor_023`: `propext, Quot.sound`
- `sun_minor_013`: `propext, Quot.sound`
- `sun_minor_012`: `propext, Quot.sound`
- `sun_det4_quadratic_zero`: `propext, Quot.sound`

## 5. Verified Lean 4 Source Code
```lean
import ConjectureForge.Prelude
open ConjectureForge

abbrev sunQuadMat (c d : Int) (i j : Nat) : Int :=
  (i : Int) * (i : Int) + c * (i : Int) * (j : Int) + d * (j : Int) * (j : Int)

lemma sun_entry_00 (c d : Int) : sunQuadMat c d 0 0 = 0 := by
  (first | rfl | decide | trivial | omega | forge_ring | simp | simp_all | (intros; rfl) | (intros; omega) | (intros; forge_ring) | (intros; decide))

lemma sun_minor_023 (c d : Int) :
    det3MinorRows123 (sunQuadMat c d) 0 2 3 = -12 * c * d := by
  (first | rfl | decide | trivial | omega | forge_ring | simp | simp_all | (intros; rfl) | (intros; omega) | (intros; forge_ring) | (intros; decide))

lemma sun_minor_013 (c d : Int) :
    det3MinorRows123 (sunQuadMat c d) 0 1 3 = -12 * c * d := by
  (first | rfl | decide | trivial | omega | forge_ring | simp | simp_all | (intros; rfl) | (intros; omega) | (intros; forge_ring) | (intros; decide))

lemma sun_minor_012 (c d : Int) :
    det3MinorRows123 (sunQuadMat c d) 0 1 2 = -4 * c * d := by
  (first | rfl | decide | trivial | omega | forge_ring | simp | simp_all | (intros; rfl) | (intros; omega) | (intros; forge_ring) | (intros; decide))

theorem sun_det4_quadratic_zero (c d : Int) :
    det4 (sunQuadMat c d) = 0 := by
  unfold det4
  rw [sun_entry_00, Int.zero_mul, sun_minor_023, sun_minor_013, sun_minor_012]
  (first | rfl | decide | trivial | omega | forge_ring | simp | simp_all | (intros; rfl) | (intros; omega) | (intros; forge_ring) | (intros; decide))
```

## 6. Frugal Quota & Cost Ledger
| Metric | Value |
| :--- | :--- |
| **LLM Requests Used** | `0 / 8` |
| **Response Cache Hits (0 quota)** | `0` |
| **L0 Zero-Cost `sorry` Holes Closed** | `5` |
| **Total Tokens (Prompt + Completion)** | `0` (`0` prefix-cached) |
| **Estimated API Spend (USD)** | `$0.00000 / $0.50` |
| **Wall-Clock Time** | `13.25s / 180s` |

## 7. Execution Trace
- [INIT] Target: 孙智伟二次型矩阵高阶秩坍缩定理 D₄(c, d) = 0 | Routing: deep=offline:symbolic-engine | fast=offline:symbolic-engine
- [STAGE 1] Loaded audited Lean 4 specification for `sun_det_quadratic_rank_collapse` (0 LLM requests used).
- [STAGE 2] Executing SymPy CAS counterexample & pattern discovery sandbox...
- [STAGE 2] CAS Result (721ms): Symbolic 4x4 determinant simplifies identically to 0
- [STAGE 4 [L0]] Running 0-token Lean 4 symbolic tactic sweep before touching LLM quota...
- [STAGE 4 [L0]] Closed 5/5 `sorry` holes for 0 tokens via ['L0:auto', 'L0:auto', 'L0:auto', 'L0:auto', 'L0:auto']!
- [STAGE 5] Theorem completely proved by L0 Symbolic Engine + CAS with 0 LLM requests!
- [STAGE 5 [NL]] Synthesizing natural-language mathematical proof / disproof...
