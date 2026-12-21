import ConjectureForge.Prelude
open ConjectureForge

lemma sun_single_triangular_square (x : Nat) :
    4 * (x * (x + 1)) + 1 = (2 * x + 1) * (2 * x + 1) := by
  (first | rfl | decide | trivial | omega | forge_ring | simp | simp_all | (intros; rfl) | (intros; omega) | (intros; forge_ring) | (intros; decide))

theorem sun_polygonal_odd_square_bridge (x y : Nat) :
    4 * (x * (x + 1)) + 4 * (y * (y + 1)) + 2
      = (2 * x + 1) * (2 * x + 1) + (2 * y + 1) * (2 * y + 1) := by
  (first | rfl | decide | trivial | omega | forge_ring | simp | simp_all | (intros; rfl) | (intros; omega) | (intros; forge_ring) | (intros; decide))
