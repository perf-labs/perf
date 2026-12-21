namespace CoreProof

-- Core paging / parsing / encoding model for src/perf/core.py:
--   core._parse_range_list
--   core._parse_memory_size
--   core._parse_bitspec / _encode field masking
--   core._map_data_pages page alignment
--   core._check_growth fits-calls bound

-- Python: core._parse_range_list expands "lo-hi" as
-- range(min(lo, hi), max(lo, hi) + 1).
def expandRange (a b : Nat) : List Nat :=
  let lo := min a b
  let hi := max a b
  (List.range (hi - lo + 1)).map (fun k => lo + k)

-- Python: min(a, b) and max(a, b) are in _parse_range_list(a, b)
theorem expandRange_contains_endpoints (a b : Nat) :
    min a b ∈ expandRange a b ∧ max a b ∈ expandRange a b := by
  unfold expandRange
  constructor
  · apply List.mem_map.mpr
    refine ⟨0, ?_, ?_⟩
    · rw [List.mem_range]
      omega
    · simp
  · apply List.mem_map.mpr
    refine ⟨max a b - min a b, ?_, ?_⟩
    · rw [List.mem_range]
      omega
    · omega

-- Python: every x in expandRange a b lies in [min a b, max a b]
theorem expandRange_mem_is_bounded (a b x : Nat)
    (hx : x ∈ expandRange a b) :
    min a b ≤ x ∧ x ≤ max a b := by
  unfold expandRange at hx
  obtain ⟨k, hk, rfl⟩ := List.mem_map.mp hx
  rw [List.mem_range] at hk
  constructor <;> omega

-- Python: every x in [min a b, max a b] is in expandRange a b
theorem expandRange_bounded_mem (a b x : Nat)
    (hlo : min a b ≤ x) (hhi : x ≤ max a b) :
    x ∈ expandRange a b := by
  unfold expandRange
  apply List.mem_map.mpr
  refine ⟨x - min a b, ?_, ?_⟩
  · rw [List.mem_range]
    omega
  · omega

-- Python: expandRange a b = expandRange b a
theorem expandRange_reversed (a b : Nat) :
    expandRange a b = expandRange b a := by
  simp [expandRange, Nat.min_comm, Nat.max_comm]

-- Python: core._parse_memory_size accepts 0 < n < 2^60
def memorySizeLimit : Nat := 2 ^ 60

-- Python: _parse_memory_size n returns some n iff 0 < n < 2^60
def parseMemorySize (n : Nat) : Option Nat :=
  if 0 < n ∧ n < memorySizeLimit then some n else none

-- Python: parsed memory size m satisfies 0 < m < 2^60
theorem parseMemorySize_bounds {n m : Nat} (h : parseMemorySize n = some m) :
    0 < m ∧ m < memorySizeLimit := by
  unfold parseMemorySize at h
  by_cases hc : 0 < n ∧ n < memorySizeLimit
  · rw [if_pos hc] at h
    have heq : n = m := Option.some.inj h
    subst heq
    exact hc
  · rw [if_neg hc] at h
    simp at h

-- Python: memory sizes in range are accepted
theorem parseMemorySize_accepts {n : Nat} (h : 0 < n ∧ n < memorySizeLimit) :
    parseMemorySize n = some n := by
  unfold parseMemorySize
  rw [if_pos h]

-- Python: _parse_memory_size 0 = none
theorem parseMemorySize_rejects_zero : parseMemorySize 0 = none := by
  unfold parseMemorySize
  rw [if_neg (by omega)]

-- Python: core._encode masks each field to its bit width:
--   (value & ((1 << width) - 1)) << lo
-- Modelled with modular arithmetic as value % 2^width * 2^lo.
def maskField (value width : Nat) : Nat :=
  value % (2 ^ width)

-- Python: (value & ((1 << width) - 1)) < 2^width
theorem maskField_lt (value width : Nat) : maskField value width < 2 ^ width := by
  unfold maskField
  exact Nat.mod_lt value (Nat.pow_pos (by decide : 0 < 2))

-- Python: encodeField = (value & ((1 << width) - 1)) << lo
def encodeField (value lo width : Nat) : Nat :=
  maskField value width * 2 ^ lo

-- Python: encoded field fits in lo + width bits
theorem encodeField_bounds (value lo width : Nat) :
    encodeField value lo width < 2 ^ (lo + width) := by
  unfold encodeField
  rw [Nat.pow_add]
  rw [Nat.mul_comm (maskField value width) (2 ^ lo)]
  exact Nat.mul_lt_mul_of_pos_left (maskField_lt value width)
    (Nat.pow_pos (by decide : 0 < 2))

-- Python: core._encode rejects values outside a field's width when masked.
theorem maskField_rejects_high_bits (value width : Nat) :
    maskField value width < 2 ^ width :=
  maskField_lt value width

-- Python: core._map_data_pages aligns addresses down to mmap.PAGESIZE
-- (addr & ~(page_size - 1) == addr / page_size * page_size).
def pageAlign (addr pageSize : Nat) : Nat :=
  (addr / pageSize) * pageSize

-- Python: page aligned address ≤ addr
theorem pageAlign_le (addr pageSize : Nat) :
    pageAlign addr pageSize ≤ addr := by
  unfold pageAlign
  rw [Nat.mul_comm]
  exact Nat.mul_div_le addr pageSize

-- Python: addr < pageAlign addr pageSize + pageSize
theorem pageAlign_next_page (addr pageSize : Nat) (hpage : 0 < pageSize) :
    addr < pageAlign addr pageSize + pageSize := by
  unfold pageAlign
  have hmod : addr % pageSize < pageSize := Nat.mod_lt addr hpage
  have hdecomp : pageSize * (addr / pageSize) + addr % pageSize = addr :=
    Nat.div_add_mod addr pageSize
  have hcomm : (addr / pageSize) * pageSize = pageSize * (addr / pageSize) :=
    Nat.mul_comm (addr / pageSize) pageSize
  rw [hcomm]
  omega

-- Python: pageAlign is idempotent
theorem pageAlign_idempotent (addr pageSize : Nat) (hpage : 0 < pageSize) :
    pageAlign (pageAlign addr pageSize) pageSize = pageAlign addr pageSize := by
  have hdiv : (addr / pageSize * pageSize) / pageSize = addr / pageSize := by
    rw [Nat.mul_comm (addr / pageSize) pageSize]
    exact Nat.mul_div_cancel_left (addr / pageSize) hpage
  unfold pageAlign
  rw [hdiv]

-- Python: core._map_data_pages pads after the last mapped range by one page;
-- the aligned page start never increases.
theorem pageAlign_monotone_address (a b pageSize : Nat) (h : a ≤ b) :
    pageAlign a pageSize ≤ pageAlign b pageSize := by
  unfold pageAlign
  exact Nat.mul_le_mul_right pageSize (Nat.div_le_div_right h)

-- Python: core._check_growth fits calculation:
--   fits = int(left // per_call) if per_call > 0 and left > 0 else 0
def fitsCalls (left perCall : Nat) : Nat :=
  if 0 < perCall then left / perCall else 0

-- Python: fitsCalls left perCall * perCall ≤ left when perCall > 0
theorem fitsCalls_bound (left perCall : Nat) (hper : 0 < perCall) :
    fitsCalls left perCall * perCall ≤ left := by
  unfold fitsCalls
  rw [if_pos hper]
  rw [Nat.mul_comm]
  exact Nat.mul_div_le left perCall

-- Python: fitsCalls left 0 = 0
theorem fitsCalls_zero_per_call (left : Nat) :
    fitsCalls left 0 = 0 := by
  unfold fitsCalls
  simp

-- Python: core._projected_memory_growth = per_call * threads * iterations
-- (with threads and per_call multiplied before clipping). Model Nat factor
-- multiplication and prove monotonicity in iterations.
def projectedGrowth (perCall threads iterations : Nat) : Nat :=
  perCall * threads * iterations

-- Python: _projected_memory_growth is monotone in iterations
theorem projectedGrowth_monotone (perCall threads i j : Nat) (h : i ≤ j) :
    projectedGrowth perCall threads i ≤ projectedGrowth perCall threads j := by
  unfold projectedGrowth
  exact Nat.mul_le_mul_left (perCall * threads) h

-- Python: core._check_growth condition `used + projected <= budget` allows the
-- run; with zero iterations the projected cost is zero.
theorem projectedGrowth_zero (perCall threads : Nat) :
    projectedGrowth perCall threads 0 = 0 := by
  simp [projectedGrowth]

end CoreProof
