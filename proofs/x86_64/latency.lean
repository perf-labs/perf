namespace HarnessLatency

def clampSub (raw overhead : Nat) : Nat := raw - overhead

theorem clampSub_ideal (overhead cost : Nat) :
    clampSub (overhead + cost) overhead = cost := by
  unfold clampSub
  exact Nat.add_sub_cancel_left overhead cost

theorem clampSub_zero_noise (overhead extra : Nat) :
    clampSub overhead (overhead + extra) = 0 := by
  unfold clampSub
  omega

theorem clampSub_le_raw (raw overhead : Nat) :
    clampSub raw overhead ≤ raw := by
  unfold clampSub
  exact Nat.sub_le raw overhead

theorem clampSub_monotone_raw {raw1 raw2 overhead : Nat}
    (h : raw1 ≤ raw2) :
    clampSub raw1 overhead ≤ clampSub raw2 overhead := by
  unfold clampSub
  omega

def perCopy (raw overhead copies : Nat) : Nat :=
  (raw - overhead) / copies

theorem perCopy_exact (overhead copies cost : Nat) (hcopies : 0 < copies) :
    perCopy (overhead + copies * cost) overhead copies = cost := by
  unfold perCopy
  rw [Nat.add_sub_cancel_left]
  exact Nat.mul_div_cancel_left cost hcopies

theorem perCopy_zero_copies (raw overhead : Nat) :
    perCopy raw overhead 0 = 0 := by
  simp [perCopy]

theorem latency_reported_cost_exact (overhead copies cost : Nat)
    (hcopies : 0 < copies) :
    perCopy (overhead + copies * cost) overhead copies = cost :=
  perCopy_exact overhead copies cost hcopies

def repeatWith {α : Type} : Nat → List α → List α → List α
  | 0, _, _ => []
  | 1, copy, _ => copy
  | n + 2, copy, between => repeatWith (n + 1) copy between ++ between ++ copy

theorem repeatWith_zero {α : Type} (copy between : List α) :
    repeatWith 0 copy between = [] := rfl

theorem repeatWith_one {α : Type} (copy between : List α) :
    repeatWith 1 copy between = copy := rfl

theorem repeatWith_succ {α : Type} (n : Nat)
    (copy between : List α) :
    repeatWith (n + 2) copy between
      = repeatWith (n + 1) copy between ++ between ++ copy := rfl

theorem repeatWith_length {α : Type} (n : Nat)
    (copy between : List α) :
    (repeatWith n copy between).length
      = n * copy.length + (n - 1) * between.length := by
  induction n with
  | zero => simp [repeatWith]
  | succ n ih =>
      cases n with
      | zero => simp [repeatWith]
      | succ k =>
          have hstep : repeatWith (k + 2) copy between
              = repeatWith (k + 1) copy between ++ between ++ copy := rfl
          have hk : k + 1 - 1 = k := by omega
          have ih' : (repeatWith (k + 1) copy between).length
              = (k + 1) * copy.length + k * between.length := by
            rw [hk] at ih
            exact ih
          rw [hstep, List.length_append, List.length_append, ih']
          have hsub : k + 2 - 1 = k + 1 := by omega
          rw [hsub]
          have hcopy : (k + 2) * copy.length
              = (k + 1) * copy.length + copy.length := by
            rw [Nat.succ_mul]
          have hbetween : (k + 1) * between.length
              = k * between.length + between.length := by
            rw [Nat.succ_mul]
          rw [hcopy, hbetween]
          omega

theorem repeatWith_nonempty {α : Type} (n : Nat) (copy between : List α)
    (_hn : 0 < n) :
    (repeatWith n copy between).length
      = n * copy.length + (n - 1) * between.length :=
  repeatWith_length n copy between

theorem repeatWith_length_copies (n : Nat) (c r : Nat) :
    (repeatWith n (List.replicate 1 (0 : Nat)) (List.replicate 1 (1 : Nat))).length
      = n + (n - 1) := by
  rw [repeatWith_length]
  simp

def guardSafe (avoid : List Nat) (reg : Nat) : Bool :=
  !(avoid.contains reg)

theorem guardSafe_not_mem {avoid : List Nat} {reg : Nat}
    (h : guardSafe avoid reg = true) :
    reg ∉ avoid := by
  intro hin
  have hcontains : avoid.contains reg = true :=
    (List.contains_iff_mem).mpr hin
  unfold guardSafe at h
  rw [hcontains] at h
  simp at h

theorem guardSafe_of_not_mem {avoid : List Nat} {reg : Nat}
    (h : reg ∉ avoid) :
    guardSafe avoid reg = true := by
  have hcontains : avoid.contains reg = false := by
    cases hc : avoid.contains reg with
    | false => rfl
    | true => exact absurd ((List.contains_iff_mem).mp hc) h
  unfold guardSafe
  rw [hcontains]
  rfl

theorem guardSafe_append (avoid : List Nat) (reg : Nat) :
    guardSafe (reg :: avoid) reg = false := by
  have hmem : reg ∈ reg :: avoid := List.mem_cons_self
  have hcontains : (reg :: avoid).contains reg = true :=
    (List.contains_iff_mem).mpr hmem
  unfold guardSafe
  rw [hcontains]
  rfl

example : perCopy (100 + 4 * 7) 100 4 = 7 := by
  apply perCopy_exact
  omega

def copiesCost : Nat → Int → Int → Int
  | 0, _, _ => 0
  | 1, copy, _ => copy
  | n + 2, copy, restore => copiesCost (n + 1) copy restore + restore + copy

theorem int_natCast_add_one (k : Nat) : ((k + 1 : Nat) : Int) = (k : Int) + 1 := by
  rw [Int.natCast_add]
  rfl

theorem int_natCast_add_two (k : Nat) : ((k + 2 : Nat) : Int) = (k : Int) + 2 := by
  rw [Int.natCast_add]
  rfl

theorem copiesCost_zero (copy restore : Int) :
    copiesCost 0 copy restore = 0 := rfl

theorem copiesCost_one (copy restore : Int) :
    copiesCost 1 copy restore = copy := rfl

theorem copiesCost_succ (n : Nat) (copy restore : Int) :
    copiesCost (n + 2) copy restore
      = copiesCost (n + 1) copy restore + restore + copy := rfl

theorem copiesCost_eq (n : Nat) (copy restore : Int) :
    copiesCost n copy restore
      = (n : Int) * copy + ((n - 1 : Nat) : Int) * restore := by
  induction n with
  | zero => simp [copiesCost]
  | succ n ih =>
      cases n with
      | zero => simp [copiesCost]
      | succ k =>
          have hstep : copiesCost (k + 2) copy restore
              = copiesCost (k + 1) copy restore + restore + copy := rfl
          have hk : k + 1 - 1 = k := by omega
          have ih' : copiesCost (k + 1) copy restore
              = ((k + 1 : Nat) : Int) * copy + (k : Int) * restore := by
            rw [hk] at ih
            exact ih
          have h1 : ((k + 1 : Nat) : Int) = (k : Int) + 1 :=
            int_natCast_add_one k
          have h2 : ((k + 2 : Nat) : Int) = (k : Int) + 2 :=
            int_natCast_add_two k
          have h3 : ((k + 2 - 1 : Nat) : Int) = (k : Int) + 1 := by
            rw [show k + 2 - 1 = k + 1 by omega, int_natCast_add_one]
          rw [hstep, ih', h2, h1, h3]
          simp only [Int.add_mul, Int.one_mul]
          omega

def latencyUnrollMain (n : Nat) (target restore loop : Int) : Int :=
  copiesCost n target restore + loop

def latencyUnrollOverheadStub (n : Nat) (stub restore loop : Int) : Int :=
  copiesCost n stub restore + loop

def latencyUnrollOverheadEmpty (n : Nat) (restore loop : Int) : Int :=
  copiesCost n 0 restore + loop

def latencyLoopMain (target loop : Int) : Int := target + loop

def latencyLoopOverhead (stub loop : Int) : Int := stub + loop

def linearCost (n : Nat) (target loop : Int) : Int := (n : Int) * target + loop

def clampNonnegative (value : Int) : Int :=
  if value < 0 then 0 else value

def chainPair (count : Nat) (target stub : Int) : Int :=
  clampNonnegative ((count : Int) * target - (count : Int) * stub)

theorem latency_unroll_empty_eq (n : Nat) (target restore loop : Int) :
    latencyUnrollMain n target restore loop
      - latencyUnrollOverheadEmpty n restore loop
      = (n : Int) * target := by
  unfold latencyUnrollMain latencyUnrollOverheadEmpty
  rw [copiesCost_eq, copiesCost_eq]
  simp only [Int.mul_zero]
  omega

theorem latency_unroll_stub_eq
    (n : Nat) (target stub restore loop : Int) :
    latencyUnrollMain n target restore loop
      - latencyUnrollOverheadStub n stub restore loop
      = (n : Int) * (target - stub) := by
  unfold latencyUnrollMain latencyUnrollOverheadStub
  rw [copiesCost_eq, copiesCost_eq]
  rw [Int.mul_sub]
  omega

theorem latency_unroll_restore_cancels
    (n : Nat) (target stub restore : Int) :
    copiesCost n target restore - copiesCost n stub restore
      = (n : Int) * (target - stub) := by
  have h := latency_unroll_stub_eq n target stub restore 0
  unfold latencyUnrollMain latencyUnrollOverheadStub at h
  simpa using h

theorem latency_unroll_single
    (target stub restore loop : Int) :
    latencyUnrollMain 1 target restore loop
      - latencyUnrollOverheadStub 1 stub restore loop
      = target - stub := by
  have h := latency_unroll_stub_eq 1 target stub restore loop
  have hcast : ((1 : Nat) : Int) = 1 := rfl
  rw [hcast, Int.one_mul] at h
  exact h

theorem latency_loop_eq (target stub loop : Int) :
    latencyLoopMain target loop - latencyLoopOverhead stub loop = target - stub := by
  unfold latencyLoopMain latencyLoopOverhead
  omega

theorem legacy_linear_2n_minus_n (n : Nat) (target loop : Int) :
    linearCost (2 * n) target loop - linearCost n target loop
      = (n : Int) * target := by
  unfold linearCost
  have h2 : ((2 * n : Nat) : Int) = 2 * (n : Int) := by
    rw [Int.natCast_mul]
    rfl
  rw [h2, Int.mul_assoc]
  omega

theorem clamp_nonnegative_of_nonpos {value : Int} (h : value ≤ 0) :
    clampNonnegative value = 0 := by
  unfold clampNonnegative
  by_cases hlt : value < 0
  · rw [if_pos hlt]
  · have heq : value = 0 := by omega
    subst heq
    simp

theorem clamp_nonnegative_of_nonneg {value : Int} (h : 0 ≤ value) :
    clampNonnegative value = value := by
  unfold clampNonnegative
  by_cases hlt : value < 0
  · omega
  · rw [if_neg hlt]

theorem chain_excess_factors (count : Nat) (target stub : Int) :
    (count : Int) * target - (count : Int) * stub
      = (count : Int) * (target - stub) := by
  rw [Int.mul_sub]

theorem chain_pair_eq_of_ge (count : Nat) {target stub : Int}
    (h : stub ≤ target) :
    chainPair count target stub = (count : Int) * (target - stub) := by
  unfold chainPair
  rw [chain_excess_factors]
  apply clamp_nonnegative_of_nonneg
  exact Int.mul_nonneg (Int.natCast_nonneg count) (by omega)

theorem chain_pair_eq_of_le (count : Nat) {target stub : Int}
    (h : target ≤ stub) :
    chainPair count target stub = 0 := by
  unfold chainPair
  rw [chain_excess_factors]
  apply clamp_nonnegative_of_nonpos
  have hbase : target - stub ≤ 0 := by omega
  exact Int.mul_nonpos_of_nonneg_of_nonpos (Int.natCast_nonneg count) hbase

theorem chain_pair_nonnegative (count : Nat) (target stub : Int) :
    0 ≤ chainPair count target stub := by
  unfold chainPair clampNonnegative
  by_cases hlt : (count : Int) * target - (count : Int) * stub < 0
  · rw [if_pos hlt]
    exact Int.le_refl 0
  · rw [if_neg hlt]
    omega

end HarnessLatency
