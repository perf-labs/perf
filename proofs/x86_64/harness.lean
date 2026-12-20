namespace Harness

-- Harness timing model (src/perf/bench.py):
--   bench._bench_measure:
--     diffs[i] = np.maximum(raw - oh, 0.0)
--   bench._calibrated_overhead(overhead_series, mode=mode)
--   bench._frame_operations(mode, iterations):
--     latency -> [], throughput -> [iterations]
--   bench._scale_row_operations(result, repeat):
--     operations *= repeat
-- Assembly measured loop:
--   rdpmc
--   imul eax, [rdi]
--   test rax, rax
--   rdpmc

-- Python: bench._bench_measure: np.maximum(raw - oh, 0.0)
-- Nat subtraction models the non-negative clamp when raw >= overhead.
def clampSub (raw overhead : Nat) : Nat := raw - overhead

-- Python: raw = overhead + cost -> max(raw - overhead, 0) = cost
theorem clampSub_ideal (overhead cost : Nat) :
    clampSub (overhead + cost) overhead = cost := by
  unfold clampSub
  exact Nat.add_sub_cancel_left overhead cost

-- Python: raw = overhead + extra -> max(raw - overhead, 0) = 0
theorem clampSub_zero_noise (overhead extra : Nat) :
    clampSub overhead (overhead + extra) = 0 := by
  unfold clampSub
  omega

-- Python: max(raw - overhead, 0) <= raw
theorem clampSub_le_raw (raw overhead : Nat) :
    clampSub raw overhead ≤ raw := by
  unfold clampSub
  exact Nat.sub_le raw overhead

-- Python: bench._build_loop_asm measured code = target + latency sink
--         bench._latency_sink(arch, code) adds the sink instruction
-- imul eax, [rdi]
-- test rax, rax
def measuredRegion (harness target synthetic : Int) : Int :=
  harness + target + synthetic

-- Python: bench._build_loop_asm overhead code = latency sink only
-- test rax, rax
def overheadRegion (harness synthetic : Int) : Int :=
  harness + synthetic

-- Python: bench._bench_measure: np.maximum(raw - oh, 0.0)
def clampNonnegative (value : Int) : Int :=
  if value < 0 then 0 else value

-- Python: if value < 0 then 0.0 else value
theorem clamp_nonnegative_of_nonneg {value : Int} (h : 0 ≤ value) :
    clampNonnegative value = value := by
  unfold clampNonnegative
  by_cases hlt : value < 0
  · omega
  · rw [if_neg hlt]

-- Python: bench._bench_measure: diffs[i] = np.maximum(raw - oh, 0.0)
def calibrated (raw overhead : Int) : Int :=
  clampNonnegative (raw - overhead)

-- Python: calibrated(measuredRegion, overheadRegion) = target
-- rdpmc
-- imul eax, [rdi]
-- test rax, rax
-- rdpmc
theorem synthetic_calibrated_exact (harness target synthetic : Int)
    (htarget : 0 ≤ target) :
    calibrated (measuredRegion harness target synthetic)
      (overheadRegion harness synthetic) = target := by
  unfold calibrated measuredRegion overheadRegion
  have hdiff :
      harness + target + synthetic - (harness + synthetic) = target := by
    omega
  rw [hdiff]
  exact clamp_nonnegative_of_nonneg htarget

-- Python: raw - harness = target + synthetic (missing overhead subtraction)
-- rdpmc
-- test rax, rax
-- rdpmc
theorem missing_synthetic_overhead_leaks
    (harness target synthetic : Int) :
    measuredRegion harness target synthetic - harness = target + synthetic := by
  unfold measuredRegion
  omega

-- Python: bench._unroll_code(code, copies) / _repeat_code_asm: copies of target
--         bench._build_loop_asm: per-iteration reload = explicit_reload
-- imul eax, [rdi]
-- test rax, rax
-- imul eax, [rdi]
-- test rax, rax
def chainMeasured (harness copies target synthetic : Int) : Int :=
  harness + copies * (target + synthetic)

-- Python: bench._build_loop_asm overhead: copies of synthetic restore only
-- test rax, rax
-- test rax, rax
def chainOverhead (harness copies synthetic : Int) : Int :=
  harness + copies * synthetic

-- Python: calibrated(chainMeasured, chainOverhead) = copies * target
theorem chain_synthetic_calibrated_exact
    (harness copies target synthetic : Int)
    (hcopies : 0 ≤ copies) (htarget : 0 ≤ target) :
    calibrated (chainMeasured harness copies target synthetic)
      (chainOverhead harness copies synthetic) = copies * target := by
  unfold calibrated chainMeasured chainOverhead
  have hdiff :
      harness + copies * (target + synthetic)
        - (harness + copies * synthetic) = copies * target := by
    rw [Int.mul_add]
    omega
  rw [hdiff]
  apply clamp_nonnegative_of_nonneg
  exact Int.mul_nonneg hcopies htarget

-- Python: bench._records(divisor=copies): (raw - overhead) / copies
def perCopy (raw overhead copies : Nat) : Nat :=
  (raw - overhead) / copies

-- Python: perCopy(overhead + copies * cost, overhead, copies) = cost
theorem perCopy_exact (overhead copies cost : Nat) (hcopies : 0 < copies) :
    perCopy (overhead + copies * cost) overhead copies = cost := by
  unfold perCopy
  rw [Nat.add_sub_cancel_left]
  exact Nat.mul_div_cancel_left cost hcopies

-- Python: chainMeasured / chainOverhead divided by copies = target
-- test rax, rax
-- imul eax, [rdi]
theorem chain_per_copy_exact
    (harness copies target synthetic : Nat) (hcopies : 0 < copies) :
    perCopy
      (harness + copies * (target + synthetic))
      (harness + copies * synthetic)
      copies = target := by
  unfold perCopy
  have hdiff :
      harness + copies * (target + synthetic)
        - (harness + copies * synthetic) = copies * target := by
    rw [Nat.mul_add]
    omega
  rw [hdiff]
  exact Nat.mul_div_cancel_left target hcopies

-- Python: arch.x86_64.call_chain_asm(... count=copies, preserve=...)
-- mov rbp, <target>
-- mov rbx, <stub>
-- test r8b, 1
-- cmovnz rbp, rbx
-- mov rax, rbp
-- call rax
-- cpuid
def chainPath (prologue copies wrapper body extra : Nat) : Nat :=
  prologue + copies * (wrapper + body) + extra

-- Python: bench._paired_chain_result: np.maximum(values[0::2] - values[1::2], 0.0)
theorem branchless_chain_residual
    (prologue copies wrapper stub delta : Nat) :
    chainPath prologue copies wrapper (stub + delta) 0
      - chainPath prologue copies wrapper stub 0 = copies * delta := by
  unfold chainPath
  have hleft :
      prologue + copies * (wrapper + (stub + delta))
        = copies * (wrapper + stub) + copies * delta + prologue := by
    rw [Nat.mul_add copies wrapper (stub + delta), Nat.mul_add copies stub delta]
    have hcomm : copies * wrapper + (copies * stub + copies * delta)
        = copies * (wrapper + stub) + copies * delta := by
      rw [Nat.mul_add copies wrapper stub]
      omega
    omega
  have hright :
      prologue + copies * (wrapper + stub)
        = copies * (wrapper + stub) + prologue := by
    omega
  rw [hleft, hright]
  omega

-- Python: branchless_chain_residual / copies = delta
theorem branchless_chain_pair_exact
    (prologue copies wrapper stub delta : Nat) (hcopies : 0 < copies) :
    (chainPath prologue copies wrapper (stub + delta) 0
      - chainPath prologue copies wrapper stub 0) / copies = delta := by
  rw [branchless_chain_residual]
  exact Nat.mul_div_cancel_left delta hcopies

-- Python: old branchy call_chain_asm path (jnz .perf_chain_stub)
-- test r8b, 1
-- jnz .perf_chain_stub
-- call rax
-- jmp .perf_chain_done
theorem branchy_chain_leaks_extra
    (prologue copies wrapper stub delta extra : Nat) :
    chainPath prologue copies wrapper (stub + delta) extra
      - chainPath prologue copies wrapper stub 0 = copies * delta + extra := by
  unfold chainPath
  have hleft :
      prologue + copies * (wrapper + (stub + delta)) + extra
        = copies * (wrapper + stub) + copies * delta + prologue + extra := by
    rw [Nat.mul_add copies wrapper (stub + delta), Nat.mul_add copies stub delta]
    have hcomm : copies * wrapper + (copies * stub + copies * delta)
        = copies * (wrapper + stub) + copies * delta := by
      rw [Nat.mul_add copies wrapper stub]
      omega
    omega
  have hright :
      prologue + copies * (wrapper + stub)
        = copies * (wrapper + stub) + prologue := by
    omega
  rw [hleft, hright]
  omega

-- Python: extra != 0 -> branchy chain residual is not exact
theorem branchy_chain_leaks_nonzero
    (prologue copies wrapper stub delta extra : Nat) (hextra : 0 < extra) :
    chainPath prologue copies wrapper (stub + delta) extra
      - chainPath prologue copies wrapper stub 0 ≠ copies * delta := by
  rw [branchy_chain_leaks_extra]
  omega

-- Python: bench._repeat_code_asm(code, count, between) / _unroll_code
-- call rax
-- movabs r11, <addr>
-- mov rax, [r11 + r8*8]
-- mov [r11], rax
-- call rax
def repeatWith {α : Type} : Nat → List α → List α → List α
  | 0, _, _ => []
  | 1, copy, _ => copy
  | n + 2, copy, between => repeatWith (n + 1) copy between ++ between ++ copy

-- Python: _repeat_code_asm count = 0 -> empty
theorem repeatWith_zero {α : Type} (copy between : List α) :
    repeatWith 0 copy between = [] := rfl

-- Python: _repeat_code_asm count = 1 -> copy
theorem repeatWith_one {α : Type} (copy between : List α) :
    repeatWith 1 copy between = copy := rfl

-- Python: _repeat_code_asm count = n + 2 -> n + 1 copies + between + copy
theorem repeatWith_succ {α : Type} (n : Nat)
    (copy between : List α) :
    repeatWith (n + 2) copy between
      = repeatWith (n + 1) copy between ++ between ++ copy := rfl

-- Python: len(repeatWith n copy between) =
--         n * len(copy) + (n - 1) * len(between)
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

-- Python: bench._build_loop_asm: repeat copies + inter_reload per copy
-- call rax
-- lfence
def copiesCost : Nat → Int → Int → Int
  | 0, _, _ => 0
  | 1, copy, _ => copy
  | n + 2, copy, restore => copiesCost (n + 1) copy restore + restore + copy

-- Python: copiesCost n copy restore =
--         n * copy + (n - 1) * restore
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
          have h1 : ((k + 1 : Nat) : Int) = (k : Int) + 1 := by
            rw [Int.natCast_add]
            rfl
          have h2 : ((k + 2 : Nat) : Int) = (k : Int) + 2 := by
            rw [Int.natCast_add]
            rfl
          have h3 : ((k + 2 - 1 : Nat) : Int) = (k : Int) + 1 := by
            rw [show k + 2 - 1 = k + 1 by omega]
            rw [Int.natCast_add]
            rfl
          rw [hstep, ih', h2, h1, h3]
          simp only [Int.add_mul, Int.one_mul]
          omega

-- Python: bench._measure_group_single unroll differential main path
def latencyUnrollMain (n : Nat) (target restore loop : Int) : Int :=
  copiesCost n target restore + loop

-- Python: bench._measure_group_single unroll differential stub path
def latencyUnrollOverheadStub (n : Nat) (stub restore loop : Int) : Int :=
  copiesCost n stub restore + loop

-- Python: bench._measure_group_single unroll differential empty path
def latencyUnrollOverheadEmpty (n : Nat) (restore loop : Int) : Int :=
  copiesCost n 0 restore + loop

-- Python: bench._measure_group_single loop latency main path
def latencyLoopMain (target loop : Int) : Int := target + loop

-- Python: bench._measure_group_single loop latency overhead path
def latencyLoopOverhead (stub loop : Int) : Int := stub + loop

-- Python: bench._measure_group_single linear unroll model
def linearCost (n : Nat) (target loop : Int) : Int := (n : Int) * target + loop

-- Python: unroll main - empty overhead = n * target
theorem latency_unroll_empty_eq (n : Nat) (target restore loop : Int) :
    latencyUnrollMain n target restore loop
      - latencyUnrollOverheadEmpty n restore loop
      = (n : Int) * target := by
  unfold latencyUnrollMain latencyUnrollOverheadEmpty
  rw [copiesCost_eq, copiesCost_eq]
  simp only [Int.mul_zero]
  omega

-- Python: unroll main - stub overhead = n * (target - stub)
theorem latency_unroll_stub_eq
    (n : Nat) (target stub restore loop : Int) :
    latencyUnrollMain n target restore loop
      - latencyUnrollOverheadStub n stub restore loop
      = (n : Int) * (target - stub) := by
  unfold latencyUnrollMain latencyUnrollOverheadStub
  rw [copiesCost_eq, copiesCost_eq]
  rw [Int.mul_sub]
  omega

-- Python: per-copy restore overhead cancels in unroll differential
theorem latency_unroll_restore_cancels
    (n : Nat) (target stub restore : Int) :
    copiesCost n target restore - copiesCost n stub restore
      = (n : Int) * (target - stub) := by
  have h := latency_unroll_stub_eq n target stub restore 0
  unfold latencyUnrollMain latencyUnrollOverheadStub at h
  simpa using h

-- Python: unroll differential with count = 1
theorem latency_unroll_single
    (target stub restore loop : Int) :
    latencyUnrollMain 1 target restore loop
      - latencyUnrollOverheadStub 1 stub restore loop
      = target - stub := by
  have h := latency_unroll_stub_eq 1 target stub restore loop
  have hcast : ((1 : Nat) : Int) = 1 := rfl
  rw [hcast, Int.one_mul] at h
  exact h

-- Python: loop latency main - overhead = target - stub
theorem latency_loop_eq (target stub loop : Int) :
    latencyLoopMain target loop - latencyLoopOverhead stub loop = target - stub := by
  unfold latencyLoopMain latencyLoopOverhead
  omega

-- Python: linearCost(2*n) - linearCost(n) = n * target
theorem unroll_2n_minus_n (n : Nat) (target loop : Int) :
    linearCost (2 * n) target loop - linearCost n target loop
      = (n : Int) * target := by
  unfold linearCost
  have h2 : ((2 * n : Nat) : Int) = 2 * (n : Int) := by
    rw [Int.natCast_mul]
    rfl
  rw [h2, Int.mul_assoc]
  omega

-- Python: np.maximum(value, 0.0) for value <= 0
theorem clamp_nonnegative_of_nonpos {value : Int} (h : value ≤ 0) :
    clampNonnegative value = 0 := by
  unfold clampNonnegative
  by_cases hlt : value < 0
  · rw [if_pos hlt]
  · have heq : value = 0 := by omega
    subst heq
    simp

-- Python: count * target - count * stub = count * (target - stub)
theorem chain_excess_factors (count : Nat) (target stub : Int) :
    (count : Int) * target - (count : Int) * stub
      = (count : Int) * (target - stub) := by
  rw [Int.mul_sub]

-- Python: bench._paired_chain_result:
--         paired = np.maximum(values[0::2] - values[1::2], 0.0)
-- call rax
-- lfence
-- call rax
-- lfence
def chainPair (count : Nat) (target stub : Int) : Int :=
  clampNonnegative ((count : Int) * target - (count : Int) * stub)

-- Python: stub <= target -> paired chain cost = count * (target - stub)
theorem chain_pair_eq_of_ge (count : Nat) {target stub : Int}
    (h : stub ≤ target) :
    chainPair count target stub = (count : Int) * (target - stub) := by
  unfold chainPair
  rw [chain_excess_factors]
  apply clamp_nonnegative_of_nonneg
  exact Int.mul_nonneg (Int.natCast_nonneg count) (by omega)

-- Python: target <= stub -> np.maximum clamps paired chain to 0
theorem chain_pair_eq_of_le (count : Nat) {target stub : Int}
    (h : target ≤ stub) :
    chainPair count target stub = 0 := by
  unfold chainPair
  rw [chain_excess_factors]
  apply clamp_nonnegative_of_nonpos
  have hbase : target - stub ≤ 0 := by omega
  exact Int.mul_nonpos_of_nonneg_of_nonpos (Int.natCast_nonneg count) hbase

-- Python: paired chain cost is non-negative
theorem chain_pair_nonnegative (count : Nat) (target stub : Int) :
    0 ≤ chainPair count target stub := by
  unfold chainPair clampNonnegative
  by_cases hlt : (count : Int) * target - (count : Int) * stub < 0
  · rw [if_pos hlt]
    exact Int.le_refl 0
  · rw [if_neg hlt]
    omega

-- Python: bench._scale_row_operations(result, scale): operations *= scale
-- rdpmc
-- call rax
-- dec r8
-- jnz .perfloop
-- rdpmc
def scaleRows (rows : List Nat) (scale : Nat) : List Nat :=
  rows.map fun value => value * scale

-- Python: scaling row operations preserves row count
theorem scaleRows_length (rows : List Nat) (scale : Nat) :
    (scaleRows rows scale).length = rows.length := by
  simp [scaleRows]

-- Python: repeated _scale_row_operations multiplies scales
theorem scaleRows_compose (rows : List Nat) (a b : Nat) :
    scaleRows (scaleRows rows a) b = scaleRows rows (a * b) := by
  induction rows with
  | nil => rfl
  | cons value rest ih =>
      simp only [scaleRows, List.map_cons]
      congr 1
      rw [Nat.mul_assoc]

-- Python: bench._modes = ("latency", "throughput")
inductive Mode where
  | latency
  | throughput

-- Python: bench._frame_operations(mode, iters) then _scale_row_operations(rep)
def recordOperations (mode : Mode) (iters rep : Nat) : Nat :=
  match mode with
  | .latency => 1
  | .throughput => iters * rep

-- Python: bench._frame_operations(.latency, iters) -> 1 per row
theorem recordOperations_latency (iters rep : Nat) :
    recordOperations .latency iters rep = 1 := rfl

-- Python: bench._frame_operations(.throughput, iters) * repeat
theorem recordOperations_throughput (iters rep : Nat) :
    recordOperations .throughput iters rep = iters * rep := rfl

-- Python: positive iterations and repeat -> positive operations
theorem recordOperations_throughput_positive (iters rep : Nat)
    (hi : 0 < iters) (hr : 0 < rep) :
    0 < recordOperations .throughput iters rep := by
  rw [recordOperations_throughput]
  exact Nat.mul_pos hi hr

-- Python: bench._records: per-operation metric = total / operations
def perOperation (total ops : Nat) : Nat :=
  total / ops

-- Python: total = ops * cost -> perOperation = cost
theorem perOperation_exact (ops cost : Nat) (hops : 0 < ops) :
    perOperation (ops * cost) ops = cost := by
  unfold perOperation
  exact Nat.mul_div_cancel_left cost hops

-- Python: throughput raw cost after overhead clamp
theorem throughput_cost_exact (iters rep overhead cost : Nat) :
    clampSub (overhead + recordOperations .throughput iters rep * cost) overhead
      = recordOperations .throughput iters rep * cost := by
  rw [recordOperations_throughput]
  exact clampSub_ideal overhead ((iters * rep) * cost)

-- Python: throughput per-operation cost after overhead clamp
theorem throughput_reported_cost_exact (iters rep overhead cost : Nat)
    (hops : 0 < recordOperations .throughput iters rep) :
    perOperation
      (clampSub
        (overhead + recordOperations .throughput iters rep * cost)
        overhead)
      (recordOperations .throughput iters rep) = cost := by
  rw [throughput_cost_exact]
  exact perOperation_exact _ cost hops

-- Python: bench._records: operations column for each row/mode
def rowOperations (mode : Mode) (iters rep rows : Nat) : List Nat :=
  match mode with
  | .latency => List.replicate rows 1
  | .throughput => scaleRows (List.replicate rows iters) rep

-- Python: throughput rows all carry iters * rep operations
theorem throughput_rowOperations_eq (iters rep rows : Nat) :
    rowOperations .throughput iters rep rows
      = List.replicate rows (recordOperations .throughput iters rep) := by
  simp only [rowOperations, scaleRows, List.map_replicate,
    recordOperations_throughput]

-- Python: latency rows all carry 1 operation
theorem latency_rowOperations_eq (rows : Nat) :
    rowOperations .latency rows 1 rows = List.replicate rows 1 := rfl

-- Python: bench._build_loop_asm: restore_values_asm after each repeat
-- call rax
-- movabs r11, <addr>
-- mov rax, [r11 + r8*8]
-- mov [r11], rax
-- call rax
def repeatReset {α : Type} (step reset : α → α) (n : Nat) (state : α) : α :=
  match n with
  | 0 => state
  | n + 1 => reset (step (repeatReset step reset n state))

-- Python: bench._restore_state_addrs: reset(step(state)) = state -> replay exact
theorem repeatReset_exact {α : Type} (step reset : α → α) (initial : α)
    (h : ∀ state, reset (step state) = state) (n : Nat) :
    repeatReset step reset n initial = initial := by
  induction n with
  | zero => rfl
  | succ n ih =>
      rw [repeatReset, ih]
      exact h initial

-- Python: bench._build_loop_asm throughput repeat:
--   iters * (rep * target + (rep - 1) * restore + loop)
-- call rax
-- movabs r11, <addr>
-- mov rax, [r11 + r8*8]
-- mov [r11], rax
-- call rax
def throughputMain (iters rep tT _tS : Int) (tR tL : Int) : Int :=
  iters * (rep * tT + (rep - 1) * tR + tL)

-- Python: bench._build_loop_asm throughput stub overhead
def throughputOverheadStub (iters rep tS tR tL : Int) : Int :=
  iters * (rep * tS + (rep - 1) * tR + tL)

-- Python: bench._build_loop_asm throughput empty overhead
def throughputOverheadEmpty (iters rep tR tL : Int) : Int :=
  iters * ((rep - 1) * tR + tL)

-- Python: throughput main - stub overhead = (iters * rep) * (tT - tS)
theorem overhead_sub_eq (iters rep tT tS tR tL : Int) :
    throughputMain iters rep tT tS tR tL
      - throughputOverheadStub iters rep tS tR tL
      = (iters * rep) * (tT - tS) := by
  unfold throughputMain throughputOverheadStub
  simp only [Int.mul_add, Int.mul_sub, Int.mul_assoc]
  omega

-- Python: same throughput subtraction with stub inputs
theorem throughput_stub_eq (iters rep tT tS tR tL : Int) :
    throughputMain iters rep tT tS tR tL
      - throughputOverheadStub iters rep tS tR tL
      = (iters * rep) * (tT - tS) :=
  overhead_sub_eq iters rep tT tS tR tL

-- Python: throughput main - empty overhead = (iters * rep) * tT
theorem throughput_empty_eq (iters rep tT tR tL : Int) :
    throughputMain iters rep tT 0 tR tL
      - throughputOverheadEmpty iters rep tR tL
      = (iters * rep) * tT := by
  unfold throughputMain throughputOverheadEmpty
  simp only [Int.mul_add, Int.mul_assoc]
  omega

-- Python: throughput per-copy restore overhead cancels
theorem throughput_restore_cancels (iters rep tT tS tR : Int) :
    iters * (rep * tT + (rep - 1) * tR)
      - iters * (rep * tS + (rep - 1) * tR)
      = (iters * rep) * (tT - tS) := by
  have h := overhead_sub_eq iters rep tT tS tR 0
  unfold throughputMain throughputOverheadStub at h
  simpa using h

-- Python: bench._bench_measure: overhead rescaled by iterations / overhead_iterations
theorem overhead_recalibration_proportional (overheadIters iters cost : Int) :
    (overheadIters * cost) * iters = (iters * cost) * overheadIters := by
  simp only [Int.mul_comm, Int.mul_left_comm]

-- Python: bench._build_loop_asm guarded-baseline fallback:
--   allowed = code_regs ∩ callee_saved_pool \ non_code_regs
--   non_code_regs = data/meta/prime registers (reloaded after t0)
-- The guard may use code-only callee-saved registers as baselines, but
-- data/meta/prime registers stay excluded so they cannot clobber a baseline
-- loaded between t0 and the guard.
def fallbackAllowed (code pool nonCode : List Nat) : List Nat :=
  (code.filter fun r => r ∈ pool).filter fun r => r ∉ nonCode

-- Python: timing_avoid = avoid - allowed keeps every non-code register out
-- of the fallback baseline pool.
theorem fallbackAllowed_disjoint (code pool nonCode : List Nat) :
    ∀ r ∈ fallbackAllowed code pool nonCode, r ∉ nonCode := by
  intro r hr
  have hnon := (List.mem_filter.mp hr).2
  exact of_decide_eq_true hnon

end Harness
