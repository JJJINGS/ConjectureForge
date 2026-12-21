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
