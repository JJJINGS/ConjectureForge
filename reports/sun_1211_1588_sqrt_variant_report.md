# ConjectureForge Formal Research Report: 孙智伟素数对猜想的强上界变体 (k ≤ ⌊√n⌋ + 2) —— 反例猎手测试

- **Conjecture ID**: `sun_1211_1588_sqrt_variant`
- **Run ID**: `run_1798122248_cf52f7`
- **Citation / Source**: Strengthened boundary variant of Z.-W. Sun, arXiv:1211.1588 Conjecture 1(i)
- **Final Verdict**: **`DISPROVED_BY_LEAN_KERNEL`**
- **Verified Lean 4 Artifact**: `lean_workspace/Verified/sun_1211_1588_sqrt_variant.lean`

## 1. Problem Statement / 命题陈述
【待检验开放变体】孙智伟原猜想断言对任意 n ≥ 1，存在 k ≤ n 使 n + k 与 n + k^2 均为素数。现检验其收紧上界猜想：对任意正整数 n ≥ 1，是否总存在 k ≤ ⌊√n⌋ + 2 使得 n + k 与 n + k^2 同时为素数？

## 2. Natural-Language Mathematical Proof or Disproof / 自然语言数学证明与证伪
**证伪（显式反例构造与穷举素因数分解）：**

原收紧猜想断言：对任意正整数 $n \ge 1$，存在非负整数 $k \le \lfloor\sqrt{n}\rfloor + 2$ 使得 $n + k$ 与 $n + k^2$ 同时为素数。**该命题不成立**，最小正整数反例为 **$n = 21$**（尽管 $1 \le n \le 20$ 时均成立）。

事实上，当 $n = 21$ 时，由于 $4^2 = 16 \le 21 < 25 = 5^2$，故 $\lfloor\sqrt{21}\rfloor = 4$，允许的搜索上界为 $0 \le k \le 6$。逐一检验全部 $7$ 个候选 $k$：
- 当 $k = 0$ 时：$(n + k, n + k^2) = (21, 21)$，其中 $n + k = 21 = 3 \times 7$ 为合数；
- 当 $k = 1$ 时：$(n + k, n + k^2) = (22, 22)$，其中 $n + k = 22 = 2 \times 11$ 为合数；
- 当 $k = 2$ 时：$(n + k, n + k^2) = (23, 25)$，其中 $n + k^2 = 25 = 5^{2}$ 为合数；
- 当 $k = 3$ 时：$(n + k, n + k^2) = (24, 30)$，其中 $n + k = 24 = 2^{3} \times 3$ 为合数；
- 当 $k = 4$ 时：$(n + k, n + k^2) = (25, 37)$，其中 $n + k = 25 = 5^{2}$ 为合数；
- 当 $k = 5$ 时：$(n + k, n + k^2) = (26, 46)$，其中 $n + k = 26 = 2 \times 13$ 为合数；
- 当 $k = 6$ 时：$(n + k, n + k^2) = (27, 57)$，其中 $n + k = 27 = 3^{3}$ 为合数；

由此可见，对一切 $k \in \{0, 1, \dots, 6\}$，$(21 + k, 21 + k^2)$ 均不可能同时为素数（注：在孙智伟教授的原猜想 $k \le n$ 下，$n = 21$ 直至 $k = 16$ 才首次使 $21 + 16 = 37$ 与 $21 + 256 = 277$ 同时为素数）。因此收紧上界变体被严格证伪。 $\blacksquare$

## 3. Stage 2 CAS Exploration & Counterexample Hunt / 计算机代数探测
- **Status**: `counterexample_found`
- **Summary**: Holds for n = 1..20, FALSE at n = 21 (bound k <= 6)
- **Range Tested**: `1 <= n <= 21` (`21` cases, `603 ms`)
- **Counterexample**: `{"n": 21, "max_k": 6, "tested_pairs": {"0": [21, 21], "1": [22, 22], "2": [23, 25], "3": [24, 30], "4": [25, 37], "5": [26, 46], "6": [27, 57]}, "true_minimal_k_in_original_sun_conjecture": 16}`

### Discovered Mathematical Clues
- Conjecture holds deceptively for the first 20 integers!
- At n = 21, floor(sqrt(21)) + 2 = 6, and for every k in 0..6 at least one of (21+k, 21+k^2) is composite.
- In Sun's original conjecture (k <= n), n = 21 succeeds only later at k = 16.

## 4. Stage 5 Lean 4 Kernel & Axiom Audit (`#print axioms`)
- **Compilation Passed**: `True`
- **Zero `sorry` (`sorryAx`-free)**: `True`
- **Spec Auditor Passed**: `True` 

### Kernel Axiom Footprint
- `sun_sqrt_variant_no_k_at_21`: `propext, Classical.choice, Quot.sound`
- `sun_1211_1588_sqrt_variant_disproved`: `propext, Classical.choice, Quot.sound`

## 5. Verified Lean 4 Source Code
```lean
import ConjectureForge.Prelude
open ConjectureForge

/-- Predicate for Zhi-Wei Sun's arXiv:1211.1588 Conjecture 1(i): both `n + k` and `n + k^2` are prime. -/
def sunPrimePair (n k : Nat) : Bool :=
  isPrimeBool (n + k) && isPrimeBool (n + k * k)

/-- Computational witness check at `n = 21` for all `k ≤ 6` (`(k - 2)^2 ≤ n` bound). -/
lemma sun_sqrt_variant_no_k_at_21 :
    ∀ k : Nat, k ≤ 6 → sunPrimePair 21 k = false := by
  exact (existsLeBool_false_iff 6 (sunPrimePair 21)).mp (by decide)

/-- Kernel-verified disproof of the `k ≤ 6` (`⌊√n⌋ + 2`) tightened variant at counterexample `n = 21`. -/
theorem sun_1211_1588_sqrt_variant_disproved :
    ¬ (∀ n : Nat, 1 ≤ n → ∃ k : Nat, (k ≤ 2 ∨ (k - 2) * (k - 2) ≤ n) ∧ sunPrimePair n k = true) := by
  intro h
  have ⟨k, hk_bound, hk_prime⟩ := h 21 (by omega)
  have hk_le : k ≤ 6 := by
    cases hk_bound with
    | inl hle2 => omega
    | inr hsq =>
      by_cases h6 : k ≤ 6
      · exact h6
      · have hge7 : 5 ≤ k - 2 := by omega
        have h25 : 25 ≤ (k - 2) * (k - 2) := Nat.mul_le_mul hge7 hge7
        omega
  have hfalse : sunPrimePair 21 k = false := sun_sqrt_variant_no_k_at_21 k hk_le
  rw [hfalse] at hk_prime
  contradiction
```

## 6. Frugal Quota & Cost Ledger
| Metric | Value |
| :--- | :--- |
| **LLM Requests Used** | `0 / 8` |
| **Response Cache Hits (0 quota)** | `0` |
| **L0 Zero-Cost `sorry` Holes Closed** | `0` |
| **Total Tokens (Prompt + Completion)** | `0` (`0` prefix-cached) |
| **Estimated API Spend (USD)** | `$0.00000 / $0.50` |
| **Wall-Clock Time** | `1.28s / 180s` |

## 7. Execution Trace
- [INIT] Target: 孙智伟素数对猜想的强上界变体 (k ≤ ⌊√n⌋ + 2) —— 反例猎手测试 | Routing: deep=offline:symbolic-engine | fast=offline:symbolic-engine
- [STAGE 1] Loaded audited Lean 4 specification for `sun_1211_1588_sqrt_variant` (0 LLM requests used).
- [STAGE 2] Executing SymPy CAS counterexample & pattern discovery sandbox...
- [STAGE 2] CAS Result (603ms): Holds for n = 1..20, FALSE at n = 21 (bound k <= 6)
- [DISPROOF] Counterexample found: {"n": 21, "max_k": 6, "tested_pairs": {"0": [21, 21], "1": [22, 22], "2": [23, 25], "3": [24, 30], "4": [25, 37], "5": [26, 46], "6": [27, 57]}, "true_minimal_k_in_original_sun_conjecture": 16}. Synthesizing Lean 4 kernel disproof...
- [STAGE 5] Lean 4 Kernel CONFIRMED DISPROOF (`sun_1211_1588_sqrt_variant_disproved`) with axioms={'sun_sqrt_variant_no_k_at_21': ['propext', 'Classical.choice', 'Quot.sound'], 'sun_1211_1588_sqrt_variant_disproved': ['propext', 'Classical.choice', 'Quot.sound']}!
- [STAGE 5 [NL]] Synthesizing natural-language mathematical proof / disproof...
