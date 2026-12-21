namespace Hypothesis

-- Hypothesis testing helper model for src/perf/cmp.py:
--   cmp._adjust_pvalues (Holm / Benjamini-Hochberg, clamp to [0, 1])
--   cmp.clt_test (intersection-union verdict: p = max of finite tests)
--   cmp._safe_alpha
--   cmp._bootstrap_ci / clt_test confidence-interval envelope around diff

-- Python: np.clip(p, 0.0, 1.0) used by _adjust_pvalues
def clamp01 (x : Int) : Int :=
  max 0 (min 1 x)

-- Python: 0 ≤ np.clip(x, 0.0, 1.0)
theorem clamp01_lower (x : Int) : 0 ≤ clamp01 x := by
  unfold clamp01
  exact Int.le_max_left 0 (min 1 x)

-- Python: np.clip(x, 0.0, 1.0) ≤ 1
theorem clamp01_upper (x : Int) : clamp01 x ≤ 1 := by
  unfold clamp01
  omega

-- Python: np.clip(x, 0.0, 1.0) lies in [0, 1]
theorem clamp01_bounds (x : Int) : 0 ≤ clamp01 x ∧ clamp01 x ≤ 1 :=
  ⟨clamp01_lower x, clamp01_upper x⟩

-- Python: clamp keeps x when 0 ≤ x ≤ 1
theorem clamp01_of_nonneg_of_le_one {x : Int} (h0 : 0 ≤ x) (h1 : x ≤ 1) :
    clamp01 x = x := by
  unfold clamp01
  rw [Int.min_eq_right h1, Int.max_eq_right h0]

-- Python: clamp maps x < 0 to 0
theorem clamp01_of_neg {x : Int} (h : x < 0) : clamp01 x = 0 := by
  unfold clamp01
  have hmin : min 1 x = x := Int.min_eq_right (by omega)
  rw [hmin, Int.max_eq_left (by omega)]

-- Python: clamp maps x > 1 to 1
theorem clamp01_of_gt_one {x : Int} (h : 1 < x) : clamp01 x = 1 := by
  unfold clamp01
  have hmin : min 1 x = 1 := Int.min_eq_left (by omega)
  rw [hmin]
  rfl

-- Python: cmp._adjust_pvalues Holm step: min(1, p * (count - position))
def holmStep (p : Int) (count position : Nat) : Int :=
  clamp01 (p * ((count - position : Nat) : Int))

-- Python: Holm adjusted p-value lies in [0, 1]
theorem holmStep_bounds (p : Int) (count position : Nat) :
    0 ≤ holmStep p count position ∧ holmStep p count position ≤ 1 :=
  clamp01_bounds _

-- Python: cmp._adjust_pvalues BH step: min(1, p * count / (position + 1))
def bhStep (p : Int) (count position : Nat) : Int :=
  clamp01 (p * (count : Int) / ((position + 1 : Nat) : Int))

-- Python: BH adjusted p-value lies in [0, 1]
theorem bhStep_bounds (p : Int) (count position : Nat) :
    0 ≤ bhStep p count position ∧ bhStep p count position ≤ 1 :=
  clamp01_bounds _

-- Python: running = max(running, value) for Holm; keeps [0, 1].
theorem holm_running_max_bounds {running value : Int}
    (hr : 0 ≤ running ∧ running ≤ 1) (hv : 0 ≤ value ∧ value ≤ 1) :
    0 ≤ max running value ∧ max running value ≤ 1 := by
  omega

-- Python: running = min(running, value) for BH; keeps [0, 1].
theorem bh_running_min_bounds {running value : Int}
    (hr : 0 ≤ running ∧ running ≤ 1) (hv : 0 ≤ value ∧ value ≤ 1) :
    0 ≤ min running value ∧ min running value ≤ 1 := by
  omega

-- Python: cmp._safe_alpha: valid alpha kept, otherwise default 0.05.
-- Modelled in integer basis points so the bounds proof stays in Int.
def safeAlpha (alpha : Int) : Int :=
  if 0 < alpha ∧ alpha < 100 then alpha else 5

-- Python: _safe_alpha lies in (0, 1)
theorem safeAlpha_bounds (alpha : Int) :
    0 < safeAlpha alpha ∧ safeAlpha alpha < 100 := by
  unfold safeAlpha
  by_cases h : 0 < alpha ∧ alpha < 100
  · rw [if_pos h]
    exact h
  · rw [if_neg h]
    decide

-- Python: _safe_alpha keeps a valid alpha
theorem safeAlpha_keeps_valid {alpha : Int} (h : 0 < alpha ∧ alpha < 100) :
    safeAlpha alpha = alpha := by
  unfold safeAlpha
  rw [if_pos h]

-- Python: _safe_alpha falls back to 0.05
theorem safeAlpha_default {alpha : Int} (h : ¬(0 < alpha ∧ alpha < 100)) :
    safeAlpha alpha = 5 := by
  unfold safeAlpha
  rw [if_neg h]

-- Python: cmp.clt_test intersection-union verdict:
--   p = max(finite p-values); significant iff p < alpha and diff finite.
-- Model list of p-values with a Nat fold.
def allBelow (alpha : Nat) : List Nat → Bool
  | [] => true
  | p :: rest => decide (p < alpha) && allBelow alpha rest

-- Python: all(p < alpha for p in ps) implies every p < alpha
theorem allBelow_sound {alpha : Nat} {ps : List Nat}
    (h : allBelow alpha ps = true) :
    ∀ p ∈ ps, p < alpha := by
  induction ps with
  | nil =>
      intro p hp
      simp at hp
  | cons p rest ih =>
      have hpair : decide (p < alpha) = true ∧ allBelow alpha rest = true := by
        have h' : (decide (p < alpha) && allBelow alpha rest) = true := h
        by_cases hp : p < alpha
        · have hd : decide (p < alpha) = true := decide_eq_true hp
          rw [hd, Bool.true_and] at h'
          exact ⟨hd, h'⟩
        · have hd : decide (p < alpha) = false := decide_eq_false hp
          rw [hd, Bool.false_and] at h'
          simp at h'
      intro q hq
      cases List.mem_cons.mp hq with
      | inl heq =>
          subst heq
          exact of_decide_eq_true hpair.1
      | inr hrest =>
          exact ih hpair.2 q hrest

-- Python: every p < alpha implies allBelow alpha ps = true
theorem allBelow_complete {alpha : Nat} {ps : List Nat}
    (h : ∀ p ∈ ps, p < alpha) :
    allBelow alpha ps = true := by
  induction ps with
  | nil => rfl
  | cons p rest ih =>
      have hp : p < alpha := h p List.mem_cons_self
      have hrest : ∀ q ∈ rest, q < alpha :=
        fun q hq => h q (List.mem_cons_of_mem p hq)
      simp [allBelow, decide_eq_true hp, ih hrest]

-- Python: cmp.clt_test p = max(finite p-values); all tests reject iff max < alpha.
def maxNat : List Nat → Nat
  | [] => 0
  | x :: rest => max x (maxNat rest)

-- Python: x ∈ xs → x ≤ max(xs)
theorem mem_le_maxNat {x : Nat} {xs : List Nat} (h : x ∈ xs) :
    x ≤ maxNat xs := by
  induction xs with
  | nil => simp at h
  | cons a rest ih =>
      cases List.mem_cons.mp h with
      | inl heq =>
          subst heq
          unfold maxNat
          exact Nat.le_max_left x (maxNat rest)
      | inr hrest =>
          unfold maxNat
          have hle := ih hrest
          have hmax : x ≤ max a (maxNat rest) :=
            Nat.le_trans hle (Nat.le_max_right a (maxNat rest))
          exact hmax

-- Python: nonempty xs and every x < alpha → max(xs) < alpha
theorem maxNat_lt_of_all {alpha : Nat} {xs : List Nat}
    (hne : xs ≠ []) (h : ∀ x ∈ xs, x < alpha) : maxNat xs < alpha := by
  induction xs with
  | nil => simp at hne
  | cons a rest ih =>
      have ha : a < alpha := h a List.mem_cons_self
      have hrest : ∀ x ∈ rest, x < alpha :=
        fun x hx => h x (List.mem_cons_of_mem a hx)
      by_cases hempty : rest = []
      · subst hempty
        simp only [maxNat]
        omega
      · have hb : maxNat rest < alpha := ih hempty hrest
        unfold maxNat
        omega

-- Python: cmp.clt_test significant = p < alpha and diff finite.
def verdict (p alpha diffFinite : Bool) : Bool :=
  p && diffFinite && alpha

-- Python: clt_test verdict is false when p fails
theorem verdict_false_if_p_fails {diffFinite : Bool} :
    verdict false diffFinite true = false := rfl

-- Python: clt_test verdict true iff p and finite diff both pass
theorem verdict_true_iff (p diffFinite : Bool) :
    verdict p diffFinite true = (p && diffFinite) := by
  cases p <;> cases diffFinite <;> rfl

-- Python: cmp.clt_test / _bootstrap_ci envelope:
--   ci_low = min(ci_low, diff); ci_high = max(ci_high, diff)
def ciEnvelope (low high point : Int) : Int × Int :=
  (min low point, max high point)

-- Python: confidence-interval envelope contains the observed diff
theorem ciEnvelope_contains_point (low high point : Int) :
    (ciEnvelope low high point).1 ≤ point ∧ point ≤ (ciEnvelope low high point).2 := by
  unfold ciEnvelope
  constructor
  · exact Int.min_le_right low point
  · exact Int.le_max_right high point

-- Python: confidence-interval low ≤ high
theorem ciEnvelope_ordered (low high point : Int) :
    (ciEnvelope low high point).1 ≤ (ciEnvelope low high point).2 := by
  have hp := ciEnvelope_contains_point low high point
  exact Int.le_trans hp.1 hp.2

-- Python: cmp._adjust_pvalues method="none" returns raw values unchanged.
def adjustNone (values : List Int) : List Int := values

-- Python: _adjust_pvalues(method="none") returns values unchanged
theorem adjustNone_identity (values : List Int) :
    adjustNone values = values := rfl

-- Python: cmp.welch_ttest diff = mean_b - mean_a; sign flips with swapped order.
def meanDiff (meanA meanB : Int) : Int := meanB - meanA

-- Python: meanDiff a b = -meanDiff b a
theorem meanDiff_antisym (a b : Int) : meanDiff a b = -meanDiff b a := by
  unfold meanDiff
  omega

-- Python: meanDiff a a = 0
theorem meanDiff_self (a : Int) : meanDiff a a = 0 := by
  unfold meanDiff
  omega

end Hypothesis
