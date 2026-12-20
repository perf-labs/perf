namespace HarnessThread

-- Threaded measurement model (src/perf/bench.py):
--   bench._thread_group(config) / _thread_alternatives(config)
--   bench._measure_group: threading.Barrier(n), one worker per entry
--   bench._frame_operations / _scale_row_operations: operations per row
--   bench._merge_slot_lists / _slots_as_columns: slot column merging
-- Assembly timing frame:
--   rdpmc
--   call rax
--   lfence
--   rdpmc

-- Python: bench._modes = ("latency", "throughput")
inductive Mode where
  | latency
  | throughput

-- Python: bench._thread_group(config) / _thread_alternatives length
def threadCount (entries : List α) : Nat :=
  entries.length

-- Python: bench._measure_group: each worker runs _measure_group_single
def workerResult {α β : Type} (fn : α → β) (entries : List α) : List β :=
  entries.map fn

-- Python: one result frame per configured thread entry
theorem workerResult_length {α β : Type} (fn : α → β) (entries : List α) :
    (workerResult fn entries).length = entries.length := by
  simp [workerResult]

-- Python: result frame belongs to a configured thread entry
theorem workerResult_mem {α β : Type} (fn : α → β) (entries : List α)
    {out : β} :
    out ∈ workerResult fn entries ↔ ∃ entry ∈ entries, fn entry = out := by
  exact List.mem_map

-- Python: empty thread config -> threadCount = 0
theorem threadCount_zero_entries [Inhabited α] (entries : List α)
    (h : entries = []) :
    threadCount entries = 0 := by
  subst h
  rfl

-- Python: bench._measure_group: threading.Barrier(n).wait(timeout=...)
def barrierProceed (total arrived : Nat) : Bool :=
  total ≤ arrived

-- Python: all worker entries arrived -> barrier releases
theorem barrier_proceed_of_all (total arrived : Nat) (h : total ≤ arrived) :
    barrierProceed total arrived = true := by
  unfold barrierProceed
  simp [h]

-- Python: missing worker entry -> barrier blocks
theorem barrier_blocked_before_all (total arrived : Nat) (h : arrived < total) :
    barrierProceed total arrived = false := by
  unfold barrierProceed
  have hnot : ¬ total ≤ arrived := by omega
  simp [hnot]

-- Python: bench._frame_operations(mode, iters) ->
--         latency [] ; throughput replicate rows iters
-- dec r8
-- jnz .perfloop
def frameOps (mode : Mode) (iters rows : Nat) : List Nat :=
  match mode with
  | .latency => []
  | .throughput => List.replicate rows iters

-- Python: latency mode has no per-row throughput operations
theorem latency_frameOps_empty (iters rows : Nat) :
    frameOps .latency iters rows = [] := rfl

-- Python: throughput frame has one operation entry per row
theorem throughput_frameOps_length (iters rows : Nat) :
    (frameOps .throughput iters rows).length = rows := by
  simp [frameOps]

-- Python: throughput frame entry = iters with rows > 0
theorem throughput_frameOps_mem (iters rows x : Nat) :
    x ∈ frameOps .throughput iters rows ↔ x = iters ∧ 0 < rows := by
  simp only [frameOps, List.mem_replicate]
  constructor
  · rintro ⟨hne, heq⟩
    exact ⟨heq, Nat.pos_of_ne_zero hne⟩
  · rintro ⟨heq, hpos⟩
    exact ⟨Nat.ne_of_gt hpos, heq⟩

-- Python: bench._measure_group: concatenate per-entry operation lists
def collectOps (mode : Mode) : List (Nat × Nat) → List Nat
  | [] => []
  | (rows, iters) :: rest => frameOps mode iters rows ++ collectOps mode rest

-- Python: latency collectOps always empty
theorem latency_collectOps_empty (pairs : List (Nat × Nat)) :
    collectOps .latency pairs = [] := by
  induction pairs with
  | nil => rfl
  | cons pair rest ih =>
      obtain ⟨rows, iters⟩ := pair
      simp [collectOps, frameOps, ih]

-- Python: bench._measure_group: sum of rows across entries
def sumRows : List (Nat × Nat) → Nat
  | [] => 0
  | (rows, _) :: rest => rows + sumRows rest

-- Python: throughput collectOps length = total rows
theorem throughput_collectOps_length (pairs : List (Nat × Nat)) :
    (collectOps .throughput pairs).length = sumRows pairs := by
  induction pairs with
  | nil => rfl
  | cons pair rest ih =>
      obtain ⟨rows, iters⟩ := pair
      simp [collectOps, frameOps, sumRows, ih]

-- Python: throughput collectOps membership preserves entry iterations/rows
theorem throughput_collectOps_mem (pairs : List (Nat × Nat)) (x : Nat) :
    x ∈ collectOps .throughput pairs ↔
      ∃ pair ∈ pairs, x = pair.2 ∧ 0 < pair.1 := by
  induction pairs with
  | nil => simp [collectOps]
  | cons pair rest ih =>
      obtain ⟨rows, iters⟩ := pair
      change x ∈ frameOps .throughput iters rows ++ collectOps .throughput rest ↔
        ∃ q ∈ (rows, iters) :: rest, x = q.2 ∧ 0 < q.1
      rw [List.mem_append, throughput_frameOps_mem, ih]
      constructor
      · rintro (⟨hx, hr⟩ | ⟨q, hq, hx, hr⟩)
        · exact ⟨(rows, iters), List.mem_cons_self, hx, hr⟩
        · exact ⟨q, List.mem_cons_of_mem _ hq, hx, hr⟩
      · rintro ⟨q, hq, hx, hr⟩
        cases List.mem_cons.mp hq with
        | inl heq =>
            subst heq
            exact Or.inl ⟨hx, hr⟩
        | inr hrest =>
            exact Or.inr ⟨q, hrest, hx, hr⟩

-- Python: bench._measure_group: max iterations across worker entries
-- dec r8
-- jnz .perfloop
def maxList : List Nat → Nat
  | [] => 0
  | x :: rest => max x (maxList rest)

-- Python: value in worker iteration list <= maxList
theorem le_maxList_of_mem {x : Nat} {xs : List Nat} (h : x ∈ xs) :
    x ≤ maxList xs := by
  induction xs with
  | nil => simp at h
  | cons a rest ih =>
      cases List.mem_cons.mp h with
      | inl heq =>
          subst heq
          unfold maxList
          exact Nat.le_max_left x (maxList rest)
      | inr hrest =>
          unfold maxList
          have hle := ih hrest
          have hmax : maxList rest ≤ max a (maxList rest) :=
            Nat.le_max_right a (maxList rest)
          omega

-- Python: maxList is zero or one of the listed iterations
theorem maxList_mem_or_zero (xs : List Nat) :
    maxList xs = 0 ∨ maxList xs ∈ xs := by
  induction xs with
  | nil => left; rfl
  | cons a rest ih =>
      unfold maxList
      by_cases h : a ≤ maxList rest
      · rw [Nat.max_eq_right h]
        cases ih with
        | inl hzero => exact Or.inl hzero
        | inr hmem => exact Or.inr (List.mem_cons_of_mem a hmem)
      · have hlt : maxList rest ≤ a := by omega
        rw [Nat.max_eq_left hlt]
        exact Or.inr List.mem_cons_self

-- Python: bench._records(..., threads=_thread_count): reported only when > 1
-- mov [r10], rax
-- add r10, 0x8
-- lfence
def reportedThreads (count : Nat) : Option Nat :=
  if 1 < count then some count else none

-- Python: single-thread benchmark omits threads field
theorem single_thread_hidden :
    reportedThreads 1 = none := by
  simp [reportedThreads]

-- Python: multi-thread benchmark reports thread count
theorem multi_thread_reported {count : Nat} (h : 1 < count) :
    reportedThreads count = some count := by
  unfold reportedThreads
  simp [h]

-- Python: bench._merge_slot_lists(slot_lists)
-- mov [r10], rax
-- add r10, 0x8
-- lfence
def mergeSlotColumns : List (List Nat) → List Nat
  | [] => []
  | xs :: rest => xs ++ mergeSlotColumns rest

-- Python: merged slot columns contain every per-thread slot
theorem mergeSlotColumns_mem (cols : List (List Nat)) (x : Nat) :
    x ∈ mergeSlotColumns cols ↔ ∃ col ∈ cols, x ∈ col := by
  induction cols with
  | nil => simp [mergeSlotColumns]
  | cons col rest ih =>
      simp only [mergeSlotColumns, List.mem_append, ih]
      constructor
      · intro h
        cases h with
        | inl hx => exact ⟨col, List.mem_cons_self, hx⟩
        | inr hx =>
            obtain ⟨c, hc, hx⟩ := hx
            exact ⟨c, List.mem_cons_of_mem _ hc, hx⟩
      · intro h
        obtain ⟨c, hc, hx⟩ := h
        cases List.mem_cons.mp hc with
        | inl heq =>
            subst heq
            exact Or.inl hx
        | inr hrest =>
            exact Or.inr ⟨c, hrest, hx⟩

-- Python: bench._merge_slot_lists: sum of merged column lengths
def sumColumnLengths : List (List Nat) → Nat
  | [] => 0
  | xs :: rest => xs.length + sumColumnLengths rest

-- Python: merging slot columns preserves total slot count
theorem mergeSlotColumns_length (cols : List (List Nat)) :
    (mergeSlotColumns cols).length = sumColumnLengths cols := by
  induction cols with
  | nil => rfl
  | cons col rest ih =>
      simp [mergeSlotColumns, sumColumnLengths, List.length_append, ih]

-- Python: threaded_iterations_cover_each: maxList covers every worker iteration
theorem threaded_iterations_cover_each (iters : List Nat) {value : Nat}
    (h : value ∈ iters) :
    value ≤ maxList iters :=
  le_maxList_of_mem h

-- Python: examples of _measure_group max iterations and slot merging
example : maxList [4, 9, 2] = 9 := rfl
example : mergeSlotColumns [[1, 2], [3]] = [1, 2, 3] := rfl
example : reportedThreads 2 = some 2 := by decide
example : reportedThreads 1 = none := rfl

end HarnessThread
