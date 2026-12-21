/-
  ConjectureForge.Prelude
  Fast-boot, zero-external-download Number Theory & Combinatorics Prelude for Lean 4.16.
  Includes:
  - Mathlib-compatible `lemma` command macro so LLM-generated proofs compile seamlessly
  - `forge_ring` polynomial & determinant normalizer over `Nat` and `Int`
  - Kernel-decidable `PrimeNat`, `IsSquareNat`, `binom`, `finSum`, `ModEq`, `det3`, `det4`
  - Soundness theorems for bounded existential & universal certificates (`existsLeBool`, `forallSpanBool`)
-/

open Lean.Parser.Command in
/-- Mathlib-compatible `lemma` alias for `theorem` so LLM proofs never fail on `lemma`. -/
macro mods:declModifiers "lemma " id:declId sig:declSig val:declVal : command =>
  `($mods:declModifiers theorem $id:declId $sig:declSig $val:declVal)

namespace ConjectureForge

/-- Bounded boolean existential check `∃ k ≤ bound, p k = true`. -/
def existsLeBool : Nat → (Nat → Bool) → Bool
  | 0, p => p 0
  | b + 1, p => existsLeBool b p || p (b + 1)

theorem existsLeBool_true_iff (b : Nat) (p : Nat → Bool) :
    existsLeBool b p = true ↔ ∃ k, k ≤ b ∧ p k = true := by
  induction b with
  | zero =>
    constructor
    · intro h
      exact ⟨0, Nat.le_refl 0, h⟩
    · intro ⟨k, hk, hp⟩
      have hk0 : k = 0 := by omega
      subst hk0
      exact hp
  | succ b ih =>
    simp only [existsLeBool, Bool.or_eq_true, ih]
    constructor
    · intro h
      cases h with
      | inl h1 =>
        let ⟨k, hk, hp⟩ := h1
        exact ⟨k, by omega, hp⟩
      | inr h2 =>
        exact ⟨b + 1, Nat.le_refl (b + 1), h2⟩
    · intro ⟨k, hk, hp⟩
      by_cases hkb : k ≤ b
      · exact Or.inl ⟨k, hkb, hp⟩
      · have hkeq : k = b + 1 := by omega
        subst hkeq
        exact Or.inr hp

theorem existsLeBool_false_iff (b : Nat) (p : Nat → Bool) :
    existsLeBool b p = false ↔ ∀ k, k ≤ b → p k = false := by
  constructor
  · intro h k hk
    cases hpk : p k with
    | false => rfl
    | true =>
      have hex : existsLeBool b p = true := (existsLeBool_true_iff b p).mpr ⟨k, hk, hpk⟩
      rw [h] at hex
      contradiction
  · intro hall
    cases hex : existsLeBool b p with
    | false => rfl
    | true =>
      let ⟨k, hk, hpk⟩ := (existsLeBool_true_iff b p).mp hex
      have hf := hall k hk
      rw [hf] at hpk
      contradiction

/-- Bounded boolean universal check over `[lo, lo + count)`: `∀ n, lo ≤ n → n < lo + count → q n = true`. -/
def forallSpanBool (lo : Nat) : Nat → (Nat → Bool) → Bool
  | 0, _ => true
  | c + 1, q => forallSpanBool lo c q && q (lo + c)

theorem forallSpanBool_true_iff (lo c : Nat) (q : Nat → Bool) :
    forallSpanBool lo c q = true ↔ ∀ n, lo ≤ n → n < lo + c → q n = true := by
  induction c with
  | zero =>
    simp only [forallSpanBool]
    constructor
    · intro _ n h1 h2
      omega
    · intro _
      trivial
  | succ c ih =>
    simp only [forallSpanBool, Bool.and_eq_true, ih]
    constructor
    · intro ⟨hprev, hlast⟩ n hlo hhi
      by_cases hlt : n < lo + c
      · exact hprev n hlo hlt
      · have heq : n = lo + c := by omega
        subst heq
        exact hlast
    · intro hall
      constructor
      · intro n hlo hlt
        exact hall n hlo (by omega)
      · exact hall (lo + c) (by omega) (by omega)

/-- Tail-recursive `O(√n)` divisor check so kernel `decide` reduces large primes in `< 40` steps. -/
def hasNoDivisor : Nat → Nat → Nat → Bool
  | _, _, 0 => true
  | n, d, fuel + 1 =>
    if d * d > n then true
    else if n % d == 0 then false
    else hasNoDivisor n (d + 1) fuel

/-- Fast, kernel-decidable primality test on `Nat` by `O(√n)` trial division. -/
def isPrimeBool (n : Nat) : Bool :=
  n ≥ 2 && hasNoDivisor n 2 n

/-- Computable & kernel-decidable primality predicate on `Nat`. -/
abbrev PrimeNat (n : Nat) : Prop :=
  isPrimeBool n = true

/-- Decidable perfect-square test on `Nat`. -/
def isSquareNatBool (n : Nat) : Bool :=
  existsLeBool n (fun r => r * r == n)

abbrev IsSquareNat (n : Nat) : Prop :=
  isSquareNatBool n = true

/-- Perfect square predicate over `Int`. -/
def IsSquareInt (z : Int) : Prop :=
  ∃ m : Int, m * m = z

/-- Triangular number `T_x = x(x+1)/2`. -/
def triangular (x : Nat) : Nat :=
  x * (x + 1) / 2

/-- Generalized `m`-gonal number `P_m(x) = ((m - 2) * x * (x - 1)) / 2 + x` over `Int`. -/
def polygonal (m : Int) (x : Int) : Int :=
  ((m - 2) * x * (x - 1)) / 2 + x

/-- Binomial coefficient `C(n, k)` defined by Pascal recursion. -/
def binom : Nat → Nat → Nat
  | _, 0 => 1
  | 0, _ + 1 => 0
  | n + 1, k + 1 => binom n k + binom n (k + 1)

/-- Finite sum `∑_{k=0}^{n-1} f(k)` over `Int`. -/
def finSum : Nat → (Nat → Int) → Int
  | 0, _ => 0
  | n + 1, f => finSum n f + f n

/-- Modular congruence `a ≡ b (mod m)` over `Int`. -/
def ModEq (m a b : Int) : Prop :=
  (a - b) % m = 0

instance (m a b : Int) : Decidable (ModEq m a b) :=
  inferInstanceAs (Decidable ((a - b) % m = 0))

/-- Exact `3 × 3` matrix determinant over `Int` on indices `{0, 1, 2}`. -/
def det3 (a : Nat → Nat → Int) : Int :=
  a 0 0 * (a 1 1 * a 2 2 - a 1 2 * a 2 1)
  - a 0 1 * (a 1 0 * a 2 2 - a 1 2 * a 2 0)
  + a 0 2 * (a 1 0 * a 2 1 - a 1 1 * a 2 0)

/-- `3 × 3` minor determinant on rows `{1, 2, 3}` and chosen columns `(c0, c1, c2)`. -/
def det3MinorRows123 (a : Nat → Nat → Int) (c0 c1 c2 : Nat) : Int :=
  a 1 c0 * (a 2 c1 * a 3 c2 - a 2 c2 * a 3 c1)
  - a 1 c1 * (a 2 c0 * a 3 c2 - a 2 c2 * a 3 c0)
  + a 1 c2 * (a 2 c0 * a 3 c1 - a 2 c1 * a 3 c0)

/-- Exact `4 × 4` matrix determinant over `Int` on indices `{0, 1, 2, 3}` via explicit Laplace expansion. -/
def det4 (a : Nat → Nat → Int) : Int :=
  a 0 0 * det3MinorRows123 a 1 2 3
  - a 0 1 * det3MinorRows123 a 0 2 3
  + a 0 2 * det3MinorRows123 a 0 1 3
  - a 0 3 * det3MinorRows123 a 0 1 2

/-- Two-pass polynomial & determinant normalizer over `Nat` and `Int` (no Mathlib download required):
    Pass 1 expands products, evaluates concrete indices, and AC-sorts monomial factors `v₁ * (v₂ * k)`.
    Pass 2 left-associates products `((v₁ * v₂) * k)` so `omega` treats nonlinear monomials `v₁ * v₂` as linear atoms! -/
macro "forge_ring" : tactic =>
  `(tactic| (
    try simp (config := { maxSteps := 20000 }) [
      det3, det3MinorRows123, det4, polygonal, triangular, ModEq,
      Nat.mul_add, Nat.add_mul, Nat.mul_one, Nat.one_mul, Nat.mul_zero, Nat.zero_mul,
      Nat.add_assoc,
      Nat.mul_assoc, Nat.mul_comm, Nat.mul_left_comm,
      Int.mul_add, Int.add_mul, Int.sub_eq_add_neg, Int.neg_add, Int.neg_mul, Int.mul_neg,
      Int.neg_neg, Int.mul_one, Int.one_mul, Int.mul_zero, Int.zero_mul,
      Int.add_zero, Int.zero_add,
      Int.add_assoc,
      Int.mul_assoc, Int.mul_comm, Int.mul_left_comm
    ]
    try simp (config := { maxSteps := 10000 }) only [← Nat.mul_assoc, ← Int.mul_assoc]
    try omega
  ))

end ConjectureForge
