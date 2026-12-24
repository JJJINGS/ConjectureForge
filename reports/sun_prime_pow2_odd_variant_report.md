# ConjectureForge Formal Research Report: 奇数的素数加 2 的幂表法猜想 (n = p + 2^k) —— 深层反例猎手测试

- **Conjecture ID**: `sun_prime_pow2_odd_variant`
- **Run ID**: `run_1798117940_6ae4d3`
- **Citation / Source**: De Polignac (1849) / Z.-W. Sun prime-plus-power representation baseline
- **Final Verdict**: **`DISPROVED_BY_LEAN_KERNEL`**
- **Verified Lean 4 Artifact**: `lean_workspace/Verified/sun_prime_pow2_odd_variant.lean`

## 1. Problem Statement
【待检验猜想】检验命题：任意大于 1 的奇数 n ≥ 3 都可以表示为 n = p + 2^k，其中 p 为素数，k ∈ ℕ。

## 2. Stage 2 CAS Exploration & Counterexample Hunt
- **Status**: `counterexample_found`
- **Summary**: Holds for 62 consecutive odd numbers (3..125), FALSE at n = 127!
- **Range Tested**: `Odd n in [3, 127]` (`63` cases, `588 ms`)
- **Counterexample**: `{"n": 127, "candidates_n_minus_2k": {"0": 126, "1": 125, "2": 123, "3": 119, "4": 111, "5": 95, "6": 63}}`

### Discovered Mathematical Clues
- Passes 62 consecutive odd integers (3 through 125) before failing at Mersenne prime n = 127!
- For n = 127 and k = 0..6, 127 - 2^k takes values 126, 125, 123, 119=7*17, 111=3*37, 95=5*19, 63=9*7 — all composite!

## 3. Stage 5 Lean 4 Kernel & Axiom Audit (`#print axioms`)
- **Compilation Passed**: `True`
- **Zero `sorry` (`sorryAx`-free)**: `True`
- **Spec Auditor Passed**: `True` 

### Kernel Axiom Footprint
- `no_prime_pow2_for_127_le_7`: `propext, Classical.choice, Quot.sound`
- `sun_prime_pow2_odd_variant_disproved`: `propext, Classical.choice, Quot.sound`

## 4. Verified Lean 4 Source Code
```lean
import ConjectureForge.Prelude
open ConjectureForge

/-- Boolean check whether `n - 2^k` is positive and prime. -/
def isPrimeMinusPow2 (n k : Nat) : Bool :=
  (2 ^ k < n) && isPrimeBool (n - 2 ^ k)

/-- Exhaustive kernel verification that `n = 127` has no `p + 2^k` representation for `k ≤ 7`. -/
lemma no_prime_pow2_for_127_le_7 :
    ∀ k : Nat, k ≤ 7 → isPrimeMinusPow2 127 k = false := by
  exact (existsLeBool_false_iff 7 (isPrimeMinusPow2 127)).mp (by decide)

/-- Kernel-verified disproof: odd integer `n = 127` cannot be written as `p + 2^k` with `p` prime. -/
theorem sun_prime_pow2_odd_variant_disproved :
    ¬ (∀ n : Nat, 3 ≤ n → n % 2 = 1 → ∃ p k : Nat, PrimeNat p ∧ p + 2 ^ k = n) := by
  intro h
  have ⟨p, k, hp, heq⟩ := h 127 (by omega) (by decide)
  have hk_le : k ≤ 7 := by
    by_cases hle : k ≤ 7
    · exact hle
    · have hge8 : 8 ≤ k := by omega
      have hpow : 2 ^ 8 ≤ 2 ^ k := Nat.pow_le_pow_right (by omega) hge8
      omega
  have hvalid : isPrimeMinusPow2 127 k = true := by
    unfold isPrimeMinusPow2
    have hlt : 2 ^ k < 127 := by
      have hp2 : 2 ≤ p := by
        unfold PrimeNat isPrimeBool at hp
        revert hp
        cases p with
        | zero => decide
        | succ p1 =>
          cases p1 with
          | zero => decide
          | succ _ => intro _; omega
      omega
    have hsub : 127 - 2 ^ k = p := by omega
    rw [hsub]
    simp [hlt, hp]
  have hfalse := no_prime_pow2_for_127_le_7 k hk_le
  rw [hfalse] at hvalid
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
| **Wall-Clock Time** | `1.37s / 180s` |

## 6. Execution Trace
- [INIT] Target: 奇数的素数加 2 的幂表法猜想 (n = p + 2^k) —— 深层反例猎手测试 | Routing: deep=offline:symbolic-engine | fast=offline:symbolic-engine
- [STAGE 1] Loaded audited Lean 4 specification for `sun_prime_pow2_odd_variant` (0 LLM requests used).
- [STAGE 2] Executing SymPy CAS counterexample & pattern discovery sandbox...
- [STAGE 2] CAS Result (588ms): Holds for 62 consecutive odd numbers (3..125), FALSE at n = 127!
- [DISPROOF] Counterexample found: {"n": 127, "candidates_n_minus_2k": {"0": 126, "1": 125, "2": 123, "3": 119, "4": 111, "5": 95, "6": 63}}. Synthesizing Lean 4 kernel disproof...
- [STAGE 5] Lean 4 Kernel CONFIRMED DISPROOF (`sun_prime_pow2_odd_variant_disproved`) with axioms={'no_prime_pow2_for_127_le_7': ['propext', 'Classical.choice', 'Quot.sound'], 'sun_prime_pow2_odd_variant_disproved': ['propext', 'Classical.choice', 'Quot.sound']}!
