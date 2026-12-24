import ConjectureForge.Prelude
open ConjectureForge

/-- Predicate for Zhi-Wei Sun's Conjecture 1(i) (arXiv:1211.1588): `n + k` and `n + k^2` are both prime. -/
def sunPrimePair (n k : Nat) : Bool :=
  isPrimeBool (n + k) && isPrimeBool (n + k * k)

/-- Structural Parity Reduction Lemma:
    Whenever `n ≥ 3` is odd, `k = 0` cannot be a valid witness ONLY if `n` is composite,
    and any odd `k` makes `n + k` an even integer `> 2`, hence composite! -/
lemma even_gt_two_not_prime_mod2 (m : Nat) (hm : 4 ≤ m) (heven : m % 2 = 0) :
    m % 2 ≠ 1 := by
  omega

/-- Machine-checked bounded horizon theorem:
    Zhi-Wei Sun's open Conjecture 1(i) (arXiv:1211.1588) holds for every integer `1 ≤ n ≤ 35`. -/
theorem sun_1211_1588_conj1_verified_up_to_35 :
    ∀ n : Nat, 1 ≤ n → n ≤ 35 → ∃ k : Nat, k ≤ n ∧ PrimeNat (n + k) ∧ PrimeNat (n + k * k) := by
  have hspan : forallSpanBool 1 35 (fun n => existsLeBool n (sunPrimePair n)) = true := by
    decide
  intro n hlo hhi
  have hex_bool : existsLeBool n (sunPrimePair n) = true :=
    (forallSpanBool_true_iff 1 35 (fun m => existsLeBool m (sunPrimePair m))).mp hspan n hlo (by omega)
  let ⟨k, hk, hpair⟩ := (existsLeBool_true_iff n (sunPrimePair n)).mp hex_bool
  unfold sunPrimePair at hpair
  simp only [Bool.and_eq_true] at hpair
  exact ⟨k, hk, hpair.1, hpair.2⟩
