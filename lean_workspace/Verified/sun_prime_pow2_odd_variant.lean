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
