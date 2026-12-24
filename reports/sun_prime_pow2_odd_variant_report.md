# ConjectureForge Formal Research Report: 奇数的素数加 2 的幂表法猜想 (n = p + 2^k) —— 深层反例猎手测试

- **Conjecture ID**: `sun_prime_pow2_odd_variant`
- **Run ID**: `run_1798122250_90c5e5`
- **Citation / Source**: De Polignac (1849) / Z.-W. Sun prime-plus-power representation baseline
- **Final Verdict**: **`DISPROVED_BY_LEAN_KERNEL`**
- **Verified Lean 4 Artifact**: `lean_workspace/Verified/sun_prime_pow2_odd_variant.lean`

## 1. Problem Statement / 命题陈述
【待检验猜想】检验命题：任意大于 1 的奇数 n ≥ 3 都可以表示为 n = p + 2^k，其中 p 为素数，k ∈ ℕ。

## 2. Natural-Language Mathematical Proof or Disproof / 自然语言数学证明与证伪
**证伪（de Polignac 奇反例 $n = 127$ 穷举证伪）：**

待检命题断言“任意奇数 $n \ge 3$ 均可表为 $p + 2^k$（$p$ 为素数，$k \in \mathbb{N}$）”。**该命题为假**，尽管从 $n = 3$ 到 $n = 125$ 连续 $62$ 个奇数全部成立，但奇数 **$n = 127$** 是首个反例。

**证明 $n = 127$ 无此表法：** 若存在素数 $p \ge 2$ 与自然数 $k$ 使得 $p + 2^k = 127$，则必有 $2^k = 127 - p \le 125$。由于 $2^7 = 128 > 127$，指数 $k$ 只能取自有限集合 $\{0, 1, 2, 3, 4, 5, 6\}$。对这 $7$ 种情形逐一做质因数分解：
- 当 $k = 0$ 时：$127 - 2^{0} = 126 = 2 \times 3^{2} \times 7$（合数）；
- 当 $k = 1$ 时：$127 - 2^{1} = 125 = 5^{3}$（合数）；
- 当 $k = 2$ 时：$127 - 2^{2} = 123 = 3 \times 41$（合数）；
- 当 $k = 3$ 时：$127 - 2^{3} = 119 = 7 \times 17$（合数）；
- 当 $k = 4$ 时：$127 - 2^{4} = 111 = 3 \times 37$（合数）；
- 当 $k = 5$ 时：$127 - 2^{5} = 95 = 5 \times 19$（合数）；
- 当 $k = 6$ 时：$127 - 2^{6} = 63 = 3^{2} \times 7$（合数）；

全部 $7$ 个差值 $127 - 2^k$ 均为合数，没有任何一个为素数。故不存在素数 $p$ 与 $k \in \mathbb{N}$ 满足 $p + 2^k = 127$，原猜想证伪。 $\blacksquare$

## 3. Stage 2 CAS Exploration & Counterexample Hunt / 计算机代数探测
- **Status**: `counterexample_found`
- **Summary**: Holds for 62 consecutive odd numbers (3..125), FALSE at n = 127!
- **Range Tested**: `Odd n in [3, 127]` (`63` cases, `604 ms`)
- **Counterexample**: `{"n": 127, "candidates_n_minus_2k": {"0": 126, "1": 125, "2": 123, "3": 119, "4": 111, "5": 95, "6": 63}}`

### Discovered Mathematical Clues
- Passes 62 consecutive odd integers (3 through 125) before failing at Mersenne prime n = 127!
- For n = 127 and k = 0..6, 127 - 2^k takes values 126, 125, 123, 119=7*17, 111=3*37, 95=5*19, 63=9*7 — all composite!

## 4. Stage 5 Lean 4 Kernel & Axiom Audit (`#print axioms`)
- **Compilation Passed**: `True`
- **Zero `sorry` (`sorryAx`-free)**: `True`
- **Spec Auditor Passed**: `True` 

### Kernel Axiom Footprint
- `no_prime_pow2_for_127_le_7`: `propext, Classical.choice, Quot.sound`
- `sun_prime_pow2_odd_variant_disproved`: `propext, Classical.choice, Quot.sound`

## 5. Verified Lean 4 Source Code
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

## 6. Frugal Quota & Cost Ledger
| Metric | Value |
| :--- | :--- |
| **LLM Requests Used** | `0 / 8` |
| **Response Cache Hits (0 quota)** | `0` |
| **L0 Zero-Cost `sorry` Holes Closed** | `0` |
| **Total Tokens (Prompt + Completion)** | `0` (`0` prefix-cached) |
| **Estimated API Spend (USD)** | `$0.00000 / $0.50` |
| **Wall-Clock Time** | `1.35s / 180s` |

## 7. Execution Trace
- [INIT] Target: 奇数的素数加 2 的幂表法猜想 (n = p + 2^k) —— 深层反例猎手测试 | Routing: deep=offline:symbolic-engine | fast=offline:symbolic-engine
- [STAGE 1] Loaded audited Lean 4 specification for `sun_prime_pow2_odd_variant` (0 LLM requests used).
- [STAGE 2] Executing SymPy CAS counterexample & pattern discovery sandbox...
- [STAGE 2] CAS Result (604ms): Holds for 62 consecutive odd numbers (3..125), FALSE at n = 127!
- [DISPROOF] Counterexample found: {"n": 127, "candidates_n_minus_2k": {"0": 126, "1": 125, "2": 123, "3": 119, "4": 111, "5": 95, "6": 63}}. Synthesizing Lean 4 kernel disproof...
- [STAGE 5] Lean 4 Kernel CONFIRMED DISPROOF (`sun_prime_pow2_odd_variant_disproved`) with axioms={'no_prime_pow2_for_127_le_7': ['propext', 'Classical.choice', 'Quot.sound'], 'sun_prime_pow2_odd_variant_disproved': ['propext', 'Classical.choice', 'Quot.sound']}!
- [STAGE 5 [NL]] Synthesizing natural-language mathematical proof / disproof...
