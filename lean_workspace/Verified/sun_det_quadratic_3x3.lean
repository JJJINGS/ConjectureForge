import ConjectureForge.Prelude
open ConjectureForge

lemma sun_det3_closed_form (c d : Int) :
    det3 (fun i j => (i : Int) * (i : Int) + c * (i : Int) * (j : Int) + d * (j : Int) * (j : Int))
      = -4 * c * d := by
  (first | rfl | decide | trivial | omega | forge_ring | simp | simp_all | (intros; rfl) | (intros; omega) | (intros; forge_ring) | (intros; decide))

theorem sun_det3_divisible_by_4 (c d : Int) :
    ModEq 4
      (det3 (fun i j => (i : Int) * (i : Int) + c * (i : Int) * (j : Int) + d * (j : Int) * (j : Int)))
      0 := by
  rw [sun_det3_closed_form]
  forge_ring
