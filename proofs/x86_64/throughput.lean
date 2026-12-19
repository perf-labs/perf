namespace HarnessThroughput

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

def scaleRows (rows : List Nat) (scale : Nat) : List Nat :=
  rows.map fun value => value * scale

theorem scaleRows_length (rows : List Nat) (scale : Nat) :
    (scaleRows rows scale).length = rows.length := by
  simp [scaleRows]

theorem scaleRows_mem (rows : List Nat) (scale value : Nat)
    (h : value ∈ rows) :
    value * scale ∈ scaleRows rows scale := by
  exact List.mem_map.mpr ⟨value, h, rfl⟩

theorem scaleRows_identity (rows : List Nat) :
    scaleRows rows 1 = rows := by
  simp [scaleRows]

theorem scaleRows_compose (rows : List Nat) (a b : Nat) :
    scaleRows (scaleRows rows a) b = scaleRows rows (a * b) := by
  induction rows with
  | nil => rfl
  | cons value rest ih =>
      simp only [scaleRows, List.map_cons, ih]
      congr 1
      rw [Nat.mul_assoc]

inductive Mode where
  | latency
  | throughput

def recordOperations (mode : Mode) (iters rep : Nat) : Nat :=
  match mode with
  | .latency => 1
  | .throughput => iters * rep

theorem recordOperations_latency (iters rep : Nat) :
    recordOperations .latency iters rep = 1 := rfl

theorem recordOperations_throughput (iters rep : Nat) :
    recordOperations .throughput iters rep = iters * rep := rfl

theorem recordOperations_throughput_positive (iters rep : Nat)
    (hi : 0 < iters) (hr : 0 < rep) :
    0 < recordOperations .throughput iters rep := by
  rw [recordOperations_throughput]
  exact Nat.mul_pos hi hr

theorem throughput_cost_exact (iters rep overhead cost : Nat) :
    clampSub (overhead + recordOperations .throughput iters rep * cost) overhead
      = recordOperations .throughput iters rep * cost := by
  rw [recordOperations_throughput]
  exact clampSub_ideal overhead ((iters * rep) * cost)

def perOperation (total ops : Nat) : Nat :=
  total / ops

theorem perOperation_exact (ops cost : Nat) (hops : 0 < ops) :
    perOperation (ops * cost) ops = cost := by
  unfold perOperation
  exact Nat.mul_div_cancel_left cost hops

theorem throughput_reported_cost_exact (iters rep overhead cost : Nat)
    (hops : 0 < recordOperations .throughput iters rep) :
    perOperation
      (clampSub
        (overhead + recordOperations .throughput iters rep * cost)
        overhead)
      (recordOperations .throughput iters rep) = cost := by
  rw [throughput_cost_exact]
  exact perOperation_exact _ cost hops

def rowOperations (mode : Mode) (iters rep rows : Nat) : List Nat :=
  match mode with
  | .latency => List.replicate rows 1
  | .throughput => scaleRows (List.replicate rows iters) rep

theorem throughput_rowOperations_eq (iters rep rows : Nat) :
    rowOperations .throughput iters rep rows
      = List.replicate rows (recordOperations .throughput iters rep) := by
  simp only [rowOperations, scaleRows, List.map_replicate,
    recordOperations_throughput]

theorem latency_rowOperations_eq (rows : Nat) :
    rowOperations .latency rows 1 rows = List.replicate rows 1 := rfl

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

def minNat (a b : Nat) : Nat := if a ≤ b then a else b

theorem minNat_le_left (a b : Nat) : minNat a b ≤ a := by
  unfold minNat
  by_cases h : a ≤ b
  · simp [h]
  · simp [h]
    omega

theorem minNat_le_right (a b : Nat) : minNat a b ≤ b := by
  unfold minNat
  by_cases h : a ≤ b
  · simp [h]
  · simp [h]

theorem minNat_eq_left {a b : Nat} (h : a ≤ b) : minNat a b = a := by
  simp [minNat, h]

theorem minNat_eq_right {a b : Nat} (h : b ≤ a) : minNat a b = b := by
  unfold minNat
  by_cases hab : a ≤ b
  · have heq : a = b := by omega
    subst heq
    simp [minNat]
  · simp [hab]

theorem minNat_ideal_overhead (_runs overhead cost : Nat) :
    minNat overhead (overhead + cost) = overhead := by
  apply minNat_eq_left
  omega

example : recordOperations .throughput 4 3 = 12 := rfl

example :
    perOperation
      (clampSub
        (100 + recordOperations .throughput 4 3 * 7)
        100)
      (recordOperations .throughput 4 3) = 7 := by
  decide

def execCount : Nat → Nat → Nat
  | 0, _ => 0
  | (i + 1), rep => rep + execCount i rep

theorem execCount_zero (rep : Nat) : execCount 0 rep = 0 := rfl

theorem execCount_succ (i rep : Nat) :
    execCount (i + 1) rep = rep + execCount i rep := rfl

theorem execCount_eq (i rep : Nat) : execCount i rep = i * rep := by
  induction i with
  | zero => simp [execCount]
  | succ i ih =>
      show rep + execCount i rep = (i + 1) * rep
      rw [ih, Nat.succ_mul]
      omega

theorem execCount_add (a b rep : Nat) :
    execCount (a + b) rep = execCount a rep + execCount b rep := by
  rw [execCount_eq, execCount_eq, execCount_eq, Nat.add_mul]

def throughputMain (iters rep tT _tS : Int) (tR tL : Int) : Int :=
  iters * (rep * tT + (rep - 1) * tR + tL)

theorem overhead_sub_eq (iters rep tT tS tR tL : Int) :
    iters * (rep * tT + (rep - 1) * tR + tL)
      - iters * (rep * tS + (rep - 1) * tR + tL)
      = (iters * rep) * (tT - tS) := by
  simp only [Int.mul_add, Int.mul_sub, Int.mul_assoc]
  omega

def throughputOverheadStub (iters rep tS tR tL : Int) : Int :=
  iters * (rep * tS + (rep - 1) * tR + tL)

theorem throughput_stub_eq (iters rep tT tS tR tL : Int) :
    throughputMain iters rep tT tS tR tL
      - throughputOverheadStub iters rep tS tR tL
      = (iters * rep) * (tT - tS) := by
  unfold throughputMain throughputOverheadStub
  exact overhead_sub_eq iters rep tT tS tR tL

theorem throughput_stub_single_copy (iters tT tS tR tL : Int) :
    throughputMain iters 1 tT tS tR tL
      - throughputOverheadStub iters 1 tS tR tL
      = iters * (tT - tS) := by
  have h := throughput_stub_eq iters 1 tT tS tR tL
  rw [h]
  simp only [Int.mul_one]

def throughputOverheadEmpty (iters rep tR tL : Int) : Int :=
  iters * ((rep - 1) * tR + tL)

theorem throughput_empty_eq (iters rep tT tR tL : Int) :
    throughputMain iters rep tT 0 tR tL
      - throughputOverheadEmpty iters rep tR tL
      = (iters * rep) * tT := by
  unfold throughputMain throughputOverheadEmpty
  simp only [Int.mul_add, Int.mul_assoc, Int.mul_zero, Int.add_zero]
  omega

theorem throughput_restore_cancels (iters rep tT tS tR : Int) :
    iters * (rep * tT + (rep - 1) * tR)
      - iters * (rep * tS + (rep - 1) * tR)
      = (iters * rep) * (tT - tS) := by
  have h := overhead_sub_eq iters rep tT tS tR 0
  simpa using h

theorem throughput_operations_eq (iters rep : Nat) :
    execCount iters rep = iters * rep :=
  execCount_eq iters rep

theorem throughput_per_operation_product
    (iters rep tT tS tR tL : Int) :
    throughputMain iters rep tT tS tR tL
      - throughputOverheadStub iters rep tS tR tL
      = (iters * rep) * (tT - tS) := by
  exact throughput_stub_eq iters rep tT tS tR tL

theorem overhead_recalibration_proportional (overheadIters iters cost : Int) :
    (overheadIters * cost) * iters = (iters * cost) * overheadIters := by
  simp only [Int.mul_assoc, Int.mul_comm, Int.mul_left_comm]

def repeatReset {α : Type} (step reset : α → α) (n : Nat) (state : α) : α :=
  match n with
  | 0 => state
  | n + 1 => reset (step (repeatReset step reset n state))

theorem repeatReset_zero {α : Type} (step reset : α → α) (state : α) :
    repeatReset step reset 0 state = state := rfl

theorem repeatReset_succ {α : Type} (step reset : α → α) (n : Nat) (state : α) :
    repeatReset step reset (n + 1) state
      = reset (step (repeatReset step reset n state)) := rfl

theorem repeatReset_exact {α : Type} (step reset : α → α) (initial : α)
    (h : ∀ state, reset (step state) = state) (n : Nat) :
    repeatReset step reset n initial = initial := by
  induction n with
  | zero => rfl
  | succ n ih =>
      rw [repeatReset_succ, ih]
      exact h initial

theorem repeatReset_obs_eq {α β : Type} (step reset : α → α) (obs : α → β)
    (initial : α)
    (hpreserve : ∀ state, obs state = obs initial →
      obs (reset (step state)) = obs initial)
    (n : Nat) :
    obs (repeatReset step reset n initial) = obs initial := by
  induction n with
  | zero => rfl
  | succ n ih =>
      rw [repeatReset_succ]
      exact hpreserve _ ih

theorem repeatReset_obs_each_copy {α β : Type} (step reset : α → α)
    (obs : α → β) (initial : α)
    (hpreserve : ∀ state, obs state = obs initial →
      obs (reset (step state)) = obs initial)
    (n : Nat) :
    ∀ k, k < n → obs (repeatReset step reset k initial) = obs initial := by
  intro k _
  exact repeatReset_obs_eq step reset obs initial hpreserve k

def listMin : List Int → Option Int
  | [] => none
  | x :: rest =>
      match listMin rest with
      | none => some x
      | some m => some (if x ≤ m then x else m)

theorem listMin_exists_of_mem : ∀ {l : List Int} {x : Int},
    x ∈ l → ∃ m, listMin l = some m := by
  intro l
  induction l with
  | nil =>
      intro x hx
      simp at hx
  | cons a rest ih =>
      intro x hx
      cases htail : listMin rest with
      | none =>
          exact ⟨a, by simp [listMin, htail]⟩
      | some m =>
          exact ⟨if a ≤ m then a else m, by simp [listMin, htail]⟩

theorem listMin_mem : ∀ {l : List Int} {m : Int},
    listMin l = some m → m ∈ l := by
  intro l
  induction l with
  | nil =>
      intro m h
      simp [listMin] at h
  | cons a rest ih =>
      intro m h
      cases htail : listMin rest with
      | none =>
          simp only [listMin, htail] at h
          have hm : m = a := (Option.some.inj h).symm
          subst hm
          exact List.mem_cons_self
      | some t =>
          simp only [listMin, htail] at h
          by_cases hle : a ≤ t
          · rw [if_pos hle] at h
            have hm : m = a := (Option.some.inj h).symm
            subst hm
            exact List.mem_cons_self
          · rw [if_neg hle] at h
            have hmt : m = t := (Option.some.inj h).symm
            subst hmt
            exact List.mem_cons_of_mem a (ih htail)

theorem listMin_le : ∀ {l : List Int} {m : Int},
    listMin l = some m → ∀ x ∈ l, m ≤ x := by
  intro l
  induction l with
  | nil =>
      intro m h
      simp [listMin] at h
  | cons a rest ih =>
      intro m h x hx
      cases htail : listMin rest with
      | none =>
          simp only [listMin, htail] at h
          have hm : m = a := (Option.some.inj h).symm
          subst hm
          cases List.mem_cons.mp hx with
          | inl heq =>
              subst heq
              exact Int.le_refl _
          | inr hrest =>
              obtain ⟨t, ht⟩ := listMin_exists_of_mem hrest
              rw [htail] at ht
              simp at ht
      | some t =>
          simp only [listMin, htail] at h
          by_cases hle : a ≤ t
          · rw [if_pos hle] at h
            have hm : m = a := (Option.some.inj h).symm
            subst hm
            cases List.mem_cons.mp hx with
            | inl heq =>
                subst heq
                exact Int.le_refl _
            | inr hrest =>
                have hx := ih htail x hrest
                omega
          · rw [if_neg hle] at h
            have hmt : m = t := (Option.some.inj h).symm
            subst hmt
            cases List.mem_cons.mp hx with
            | inl heq =>
                subst heq
                omega
            | inr hrest =>
                exact ih htail x hrest

theorem listMin_cons_le_head (x : Int) (rest : List Int) :
    ∀ {m : Int}, listMin (x :: rest) = some m → m ≤ x := by
  intro m h
  cases htail : listMin rest with
  | none =>
      simp only [listMin, htail] at h
      have hm : m = x := (Option.some.inj h).symm
      subst hm
      exact Int.le_refl _
  | some t =>
      simp only [listMin, htail] at h
      by_cases hle : x ≤ t
      · rw [if_pos hle] at h
        have hm : m = x := (Option.some.inj h).symm
        subst hm
        exact Int.le_refl _
      · rw [if_neg hle] at h
        have hmt : m = t := (Option.some.inj h).symm
        subst hmt
        omega

end HarnessThroughput
