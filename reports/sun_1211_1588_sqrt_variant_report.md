# ConjectureForge Formal Research Report: 孙智伟素数对猜想的强上界变体 (k ≤ ⌊√n⌋ + 2) —— 反例猎手测试

- **Conjecture ID**: `sun_1211_1588_sqrt_variant`
- **Run ID**: `run_1798120645_235d03`
- **Citation / Source**: Strengthened boundary variant of Z.-W. Sun, arXiv:1211.1588 Conjecture 1(i)
- **Final Verdict**: **`DISPROVED_BY_LEAN_KERNEL`**
- **Verified Lean 4 Artifact**: `lean_workspace/Verified/sun_1211_1588_sqrt_variant.lean`

## 1. Problem Statement
【待检验开放变体】孙智伟原猜想断言对任意 n ≥ 1，存在 k ≤ n 使 n + k 与 n + k^2 均为素数。现检验其收紧上界猜想：对任意正整数 n ≥ 1，是否总存在 k ≤ ⌊√n⌋ + 2 使得 n + k 与 n + k^2 同时为素数？

## 2. Stage 2 CAS Exploration & Counterexample Hunt
- **Status**: `counterexample_found`
- **Summary**: Holds for n = 1..20, FALSE at n = 21 (bound k <= 6)
- **Range Tested**: `1 <= n <= 21` (`21` cases, `593 ms`)
- **Counterexample**: `{"n": 21, "max_k": 6, "tested_pairs": {"0": [21, 21], "1": [22, 22], "2": [23, 25], "3": [24, 30], "4": [25, 37], "5": [26, 46], "6": [27, 57]}, "true_minimal_k_in_original_sun_conjecture": 16}`

### Discovered Mathematical Clues
- Conjecture holds deceptively for the first 20 integers!
- At n = 21, floor(sqrt(21)) + 2 = 6, and for every k in 0..6 at least one of (21+k, 21+k^2) is composite.
- In Sun's original conjecture (k <= n), n = 21 succeeds only later at k = 16.

## 3. Stage 5 Lean 4 Kernel & Axiom Audit (`#print axioms`)
- **Compilation Passed**: `True`
- **Zero `sorry` (`sorryAx`-free)**: `True`
- **Spec Auditor Passed**: `True` 

### Kernel Axiom Footprint
- `sun_sqrt_variant_no_k_at_21`: `propext, Classical.choice, Quot.sound`
- `sun_1211_1588_sqrt_variant_disproved`: `propext, Classical.choice, Quot.sound`

## 4. Verified Lean 4 Source Code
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

## 5. Frugal Quota & Cost Ledger
| Metric | Value |
| :--- | :--- |
| **LLM Requests Used** | `0 / 8` |
| **Response Cache Hits (0 quota)** | `0` |
| **L0 Zero-Cost `sorry` Holes Closed** | `0` |
| **Total Tokens (Prompt + Completion)** | `0` (`0` prefix-cached) |
| **Estimated API Spend (USD)** | `$0.00000 / $0.50` |
| **Wall-Clock Time** | `1.23s / 180s` |

## 6. Execution Trace
- [INIT] Target: 孙智伟素数对猜想的强上界变体 (k ≤ ⌊√n⌋ + 2) —— 反例猎手测试 | Routing: deep=offline:symbolic-engine | fast=offline:symbolic-engine
- [STAGE 1] Loaded audited Lean 4 specification for `sun_1211_1588_sqrt_variant` (0 LLM requests used).
- [STAGE 2] Executing SymPy CAS counterexample & pattern discovery sandbox...
- [STAGE 2] CAS Result (593ms): Holds for n = 1..20, FALSE at n = 21 (bound k <= 6)
- [DISPROOF] Counterexample found: {"n": 21, "max_k": 6, "tested_pairs": {"0": [21, 21], "1": [22, 22], "2": [23, 25], "3": [24, 30], "4": [25, 37], "5": [26, 46], "6": [27, 57]}, "true_minimal_k_in_original_sun_conjecture": 16}. Synthesizing Lean 4 kernel disproof...
- [STAGE 5] Lean 4 Kernel CONFIRMED DISPROOF (`sun_1211_1588_sqrt_variant_disproved`) with axioms={'sun_sqrt_variant_no_k_at_21': ['propext', 'Classical.choice', 'Quot.sound'], 'sun_1211_1588_sqrt_variant_disproved': ['propext', 'Classical.choice', 'Quot.sound']}!
