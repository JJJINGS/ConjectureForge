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
