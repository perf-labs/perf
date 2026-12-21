namespace Prune

-- x86_64.prune_features(blob, base) classifies every decoded instruction:
--   rdtsc                       -> {"branches": false, "memory": false}
--   lea rax, [rdi + rsi*2]      -> {"branches": false, "memory": false}
--   nop dword ptr [rax]         -> {"branches": false, "memory": false}
--   mov rax, [rdi]              -> {"branches": false, "memory": true}
--   cmp rax, 5; jl .L1; .L1:    -> {"branches": true,  "memory": false}
--   push rax; ret               -> {"branches": true,  "memory": true}
--   movsb; xlatb                -> {"branches": false, "memory": true}
--   sysretq                     -> {"branches": true,  "memory": true}
--   xabort                      -> {"branches": true,  "memory": false}
--   je +1; nop (jump to blob end) -> {"branches": true,  "memory": true}
--
-- x86_64._decode_complete returns None for empty, truncated, or undecodable
-- bytes, and x86_64.range_prune_features returns None in the same cases.
--
-- mca._prune_for_target / mca._prune_combos consume the feature record:
--   branch       dropped when features["branches"] is false
--   dcache, dtlb dropped when features["memory"] is false

structure Insn where
  mem : Bool
  branch : Bool
  classMem : Bool
  classBranch : Bool

-- Python equivalent: any(flag(i) for i in insns)
def agg (flag : Insn → Bool) : List Insn → Bool
  | [] => false
  | i :: rest => flag i || agg flag rest

-- Python equivalent:
--   agg(feature, insns) = false -> every instruction has feature = false
--   (no false positive in the aggregated classifier flag)
theorem agg_eq_false {flag : Insn → Bool} {insns : List Insn}
    (h : agg flag insns = false) : ∀ i ∈ insns, flag i = false := by
  induction insns with
  | nil =>
      intro i hi
      simp at hi
  | cons a rest ih =>
      have hpair : flag a = false ∧ agg flag rest = false := by
        have h2 : (flag a || agg flag rest) = false := h
        cases ha : flag a with
        | false =>
            refine ⟨rfl, ?_⟩
            simpa [ha] using h2
        | true =>
            simp [ha] at h2
      intro i hi
      cases List.mem_cons.mp hi with
      | inl heq =>
          subst heq
          exact hpair.1
      | inr hrest =>
          exact ih hpair.2 i hrest

-- Python equivalent:
--   for each instruction: actual access -> classifier flag
--   if no instruction has the classifier flag, no instruction has the access
--   (used for x86_64.prune_features / range_prune_features soundness)
theorem agg_sound {flag actual : Insn → Bool} {insns : List Insn}
    (hsound : ∀ i ∈ insns, actual i = true → flag i = true)
    (hagg : agg flag insns = false) : ∀ i ∈ insns, actual i = false := by
  intro i hi
  cases hm : actual i with
  | false => rfl
  | true =>
      have hflag := hsound i hi hm
      have hno := agg_eq_false hagg i hi
      rw [hflag] at hno
      simp at hno

-- Python equivalent:
--   {"branches": None | some Bool, "memory": None | some Bool}
-- None is the unknown state used when decoding fails or exploration is empty.
structure Features where
  branches : Option Bool
  memory : Option Bool
deriving DecidableEq

-- Python equivalent:
--   x86_64.prune_features:
--     branches = is_call or is_jump or is_return_mnemonic
--                or mnemonic in _CONTROL_FAULT_MNEMONICS or is_branch_mnemonic
--   asm: cmp rax, 5; jl .L1; nop; .L1:  (branches = some true)
--   asm: rdtsc; lea rax, [rdi + rsi*2]; nop dword ptr [rax]
--        (branches = some false)
--   mca._prune_combos:
--     if not features.get("branches"): prunable.append("branch")
def dropBranch (feat : Features) : Bool :=
  match feat.branches with
  | some false => true
  | _ => false

-- Python equivalent:
--   x86_64.prune_features:
--     memory = operand_memory (except lea/nop)
--              or mnemonic in _IMPLICIT_MEMORY_MNEMONICS
--              or stateful memory (except non-memory stateful)
--   asm: mov rax, [rdi]; movsb; xlatb  (memory = some true)
--   asm: rdtsc; lea rax, [rdi + rsi*2]; nop dword ptr [rax]
--        (memory = some false)
--   mca._prune_combos:
--     if not features.get("memory"): prunable.extend(("dcache", "dtlb"))
def dropCaches (feat : Features) : Bool :=
  match feat.memory with
  | some false => true
  | _ => false

-- x86_64.prune_features returns bools, so `dropBranch` is true exactly when
-- the branch feature is classified false.
theorem dropBranch_eq_true {feat : Features} :
    dropBranch feat = true ↔ feat.branches = some false := by
  cases hb : feat.branches with
  | none => simp [dropBranch, hb]
  | some b =>
      cases b with
      | false => simp [dropBranch, hb]
      | true => simp [dropBranch, hb]

-- x86_64.prune_features returns bools, so `dropCaches` is true exactly when
-- the memory feature is classified false.
theorem dropCaches_eq_true {feat : Features} :
    dropCaches feat = true ↔ feat.memory = some false := by
  cases hm : feat.memory with
  | none => simp [dropCaches, hm]
  | some b =>
      cases b with
      | false => simp [dropCaches, hm]
      | true => simp [dropCaches, hm]

-- Python equivalent (mca._prune_for_target):
--   if (data or {}).get("mem"):
--       features["memory"] = True
-- asm: mov eax, 42; --data[0x1000]=1  (caches must be retained)
def forceMemory (feat : Features) (hasMem : Bool) : Features :=
  if hasMem then ⟨feat.branches, some true⟩ else feat

-- Explicit memory data always prevents cache pruning.
theorem dropCaches_forceMemory_true (feat : Features) :
    dropCaches (forceMemory feat true) = false := by
  simp [forceMemory, dropCaches]

-- Python equivalent (x86_64.prune_features returns None on bad decode;
-- mca._target_features returns unknown True features on empty exploration):
--   {"branches": feat.branches, "memory": None}
-- asm: truncated bytes 90 ff  (unknown memory keeps dcache/dtlb)
def unknownMemory (feat : Features) : Features :=
  ⟨feat.branches, none⟩

-- Unknown memory never drops the cache axes.
theorem dropCaches_unknownMemory (feat : Features) :
    dropCaches (unknownMemory feat) = false := by
  simp [unknownMemory, dropCaches]

-- Unknown memory leaves the branch decision unchanged.
theorem dropBranch_unknownMemory (feat : Features) :
    dropBranch (unknownMemory feat) = dropBranch feat := rfl

-- Python equivalent: unknown branch features keep the branch axis.
-- asm: undecodable/unknown classifier -> branch stays enabled.
def unknownBranches (feat : Features) : Features :=
  ⟨none, feat.memory⟩

-- Python: unknown branches never drop the branch axis
theorem dropBranch_unknownBranches (feat : Features) :
    dropBranch (unknownBranches feat) = false := rfl

-- Python: unknown branches leave the cache decision unchanged
theorem dropCaches_unknownBranches (feat : Features) :
    dropCaches (unknownBranches feat) = dropCaches feat := rfl

-- Python equivalent (mca._target_features):
--   if not solutions:
--       return {"branches": True, "memory": True}
-- asm: truncated/unexplorable target 90 ff  (no pruning)
def exploreFeatures (solutionCount : Nat) (branches memory : Bool) : Features :=
  if solutionCount = 0 then ⟨some true, some true⟩ else ⟨some branches, some memory⟩

-- Empty exploration keeps both branch and cache axes.
theorem exploreFeatures_zero_no_drop (branches memory : Bool) :
    dropBranch (exploreFeatures 0 branches memory) = false
      ∧ dropCaches (exploreFeatures 0 branches memory) = false := by
  simp [exploreFeatures, dropBranch, dropCaches]

-- Python equivalent:
--   staticFeatures complete insns =
--     if complete then {"branches": some (agg classBranch),
--                       "memory": some (agg classMem)}
--     else None
-- where complete comes from x86_64._decode_complete (covered == len(raw)).
def staticFeatures (complete : Bool) (insns : List Insn) : Option Features :=
  if complete then
    some ⟨some (agg Insn.classBranch insns), some (agg Insn.classMem insns)⟩
  else
    none

-- Python equivalent: (dropBranch(feat), dropCaches(feat)); None -> (False, False)
def pruneDecision : Option Features → Bool × Bool
  | none => (false, false)
  | some feat => (dropBranch feat, dropCaches feat)

-- Python equivalent: undecodable bytes (None) never drop an axis.
-- asm: 90 ff (truncated) -> no pruning
theorem pruneDecision_none : pruneDecision none = (false, false) := rfl

-- Python equivalent: incomplete decode (x86_64._decode_complete -> None)
-- never drops an axis.
-- asm: 90 ff (truncated) -> no pruning
theorem pruneDecision_incomplete (insns : List Insn) :
    pruneDecision (staticFeatures false insns) = (false, false) := by
  simp [staticFeatures, pruneDecision]

-- Python equivalent: quiet classifier prunes both branch and cache axes.
-- asm: rdtsc; lea rax, [rdi + rsi*2]; nop dword ptr [rax]
--      -> pruneDecision = (true, true)
theorem pruneDecision_complete_quiet {insns : List Insn}
    (haggBranch : agg Insn.classBranch insns = false)
    (haggMem : agg Insn.classMem insns = false) :
    pruneDecision (staticFeatures true insns) = (true, true) := by
  have hb :
      dropBranch ⟨some (agg Insn.classBranch insns), some (agg Insn.classMem insns)⟩
        = true := by
    simp [dropBranch, haggBranch]
  have hm :
      dropCaches ⟨some (agg Insn.classBranch insns), some (agg Insn.classMem insns)⟩
        = true := by
    simp [dropCaches, haggMem]
  simp [staticFeatures, pruneDecision, hb, hm]

-- Python equivalent:
--   mca._prune_for_target -> mca._prune_combos(combos, features)
-- If every actual branch/memory access is reflected by its classifier flag,
-- and both aggregated classifier flags are false, then no instruction in the
-- region accesses memory or branches, and both axes are safely pruned.
-- asm: mov eax, 42; rdtsc; lea rax, [rdi + rsi*2]; nop dword ptr [rax]
--      -> no memory, no branch, pruneDecision = (true, true)
theorem prune_sound {insns : List Insn}
    (hsoundMem : ∀ i ∈ insns, i.mem = true → i.classMem = true)
    (hsoundBranch : ∀ i ∈ insns, i.branch = true → i.classBranch = true)
    (haggMem : agg Insn.classMem insns = false)
    (haggBranch : agg Insn.classBranch insns = false) :
    (∀ i ∈ insns, i.mem = false)
      ∧ (∀ i ∈ insns, i.branch = false)
      ∧ pruneDecision (staticFeatures true insns) = (true, true) := by
  refine ⟨agg_sound hsoundMem haggMem, agg_sound hsoundBranch haggBranch, ?_⟩
  exact pruneDecision_complete_quiet haggBranch haggMem

-- Python equivalent: dropping the branch axis is sound only when the static
-- branch classifier is false for the whole region.
-- asm: cmp rax, 5; jl .L1; nop; .L1:  (branches = some true, not dropped)
-- asm: mov eax, 42; rdtsc              (branches = some false, dropped)
theorem dropBranch_sound {feat : Features} {insns : List Insn}
    (hsoundBranch : ∀ i ∈ insns, i.branch = true → i.classBranch = true)
    (hfeat : feat = ⟨some (agg Insn.classBranch insns), some (agg Insn.classMem insns)⟩)
    (hdrop : dropBranch feat = true) :
    ∀ i ∈ insns, i.branch = false := by
  have haggBranch : agg Insn.classBranch insns = false := by
    have hsome : feat.branches = some false := dropBranch_eq_true.mp hdrop
    rw [hfeat] at hsome
    exact Option.some.inj hsome
  exact agg_sound hsoundBranch haggBranch

-- Python equivalent: dropping dcache/dtlb is sound only when the static
-- memory classifier is false for the whole region.
-- asm: mov rax, [rdi]; movsb; xlatb   (memory = some true, not dropped)
-- asm: mov eax, 42; lea rax, [rdi + rsi*2]  (memory = some false, dropped)
theorem dropCaches_sound {feat : Features} {insns : List Insn}
    (hsoundMem : ∀ i ∈ insns, i.mem = true → i.classMem = true)
    (hfeat : feat = ⟨some (agg Insn.classBranch insns), some (agg Insn.classMem insns)⟩)
    (hdrop : dropCaches feat = true) :
    ∀ i ∈ insns, i.mem = false := by
  have haggMem : agg Insn.classMem insns = false := by
    have hsome : feat.memory = some false := dropCaches_eq_true.mp hdrop
    rw [hfeat] at hsome
    exact Option.some.inj hsome
  exact agg_sound hsoundMem haggMem

end Prune
