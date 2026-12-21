namespace HarnessMemory

-- Memory replay/restore model (src/perf/bench.py, src/perf/arch/x86_64.py):
--   bench._per_iter_data / _fill_evict_tables pack value slots
--   bench._restore_state_addrs(models, meta) computes the restore set
--   arch.x86_64.restore_values_asm(meta, data_ptr, addrs) emits restore asm
--   bench._build_loop_asm: inter_reload / per-iteration data_iter reload
-- Assembly restore sequence:
--   call rax
--   movabs r11, <values>
--   mov rax, [r11 + r8*8]
--   movabs r11, <addr>
--   mov [r11], rax
--   call rax

-- Python: bench._entry_data / arch.x86_64.data_setup_asm pack little-endian words
-- mov r12, <addr>
-- mov byte ptr [r12], <value>
-- mov dword ptr [r12], <value>
-- mov rax, <value>
-- mov qword ptr [r12], rax
def byteOf (word : Nat) (idx : Nat) : Nat :=
  (word / 256 ^ idx) % 256

-- Python: bench._per_iter_data value table memory image
abbrev Mem := Nat → Nat

-- Python: bench._restore_state_addrs entry = (addr, length, word)
abbrev Entry := Nat × Nat × Nat

-- Python: entryAddr (addr, length, word) = addr
def entryAddr (e : Entry) : Nat := e.1

-- Python: entryLen (addr, length, word) = length
def entryLen (e : Entry) : Nat := e.2.1

-- Python: entryWord (addr, length, word) = word
def entryWord (e : Entry) : Nat := e.2.2

-- Python: bench._restore_state_addrs overlap test addr <= x < addr + len
abbrev coversEntry (e : Entry) (x : Nat) : Prop :=
  entryAddr e ≤ x ∧ x < entryAddr e + entryLen e

-- Python: restore_values_asm writes later entries over earlier bytes
def storeEntry (mem : Mem) (e : Entry) : Mem :=
  fun y => if coversEntry e y then byteOf (entryWord e) (y - entryAddr e) else mem y

-- Python: bench._per_iter_data / restore_values_asm: List.foldl storeEntry mem entries
def applyEntries (mem : Mem) (entries : List Entry) : Mem :=
  entries.foldl storeEntry mem

-- Python: last writer covering byte x wins (later entries override earlier ones)
def lastCoverByte : List Entry → Nat → Option Nat
  | [], _ => none
  | e :: rest, x =>
      match lastCoverByte rest x with
      | some v => some v
      | none =>
          if coversEntry e x then some (byteOf (entryWord e) (x - entryAddr e)) else none

-- Python: bench._restore_state_addrs / restore_values_asm last-write-wins replay
theorem applyEntries_byte (entries : List Entry) (mem : Mem) (x : Nat) :
    applyEntries mem entries x = (lastCoverByte entries x).getD (mem x) := by
  induction entries generalizing mem with
  | nil => rfl
  | cons e rest ih =>
      have hstep : applyEntries mem (e :: rest) = applyEntries (storeEntry mem e) rest := rfl
      rw [hstep, ih]
      cases hlast : lastCoverByte rest x with
      | none =>
          have hhead : lastCoverByte (e :: rest) x =
              (if coversEntry e x then some (byteOf (entryWord e) (x - entryAddr e))
               else none) := by
            simp only [lastCoverByte, hlast]
          rw [hhead]
          by_cases hc : coversEntry e x
          · rw [if_pos hc]
            simp [storeEntry, hc]
          · rw [if_neg hc]
            simp [storeEntry, hc]
      | some v =>
          have hhead : lastCoverByte (e :: rest) x = some v := by
            simp only [lastCoverByte, hlast]
          rw [hhead]
          rfl

-- Python: no restore entry covers x -> mem x unchanged
theorem lastCoverByte_eq_none {entries : List Entry} {x : Nat}
    (h : ∀ e ∈ entries, ¬coversEntry e x) : lastCoverByte entries x = none := by
  induction entries with
  | nil => rfl
  | cons e rest ih =>
      have hrest : lastCoverByte rest x = none :=
        ih (fun e' he' => h e' (List.mem_cons_of_mem e he'))
      have hhead : ¬coversEntry e x := h e List.mem_cons_self
      simp [lastCoverByte, hrest, hhead]

-- Python: any covering restore entry -> a replay byte exists
theorem lastCoverByte_ne_none_of_exists {entries : List Entry} {x : Nat}
    (h : ∃ e ∈ entries, coversEntry e x) : ∃ v, lastCoverByte entries x = some v := by
  induction entries with
  | nil =>
      obtain ⟨e, he, _⟩ := h
      simp at he
  | cons a rest ih =>
      obtain ⟨e, he, hcov⟩ := h
      cases List.mem_cons.mp he with
      | inl heq =>
          subst heq
          cases hlast : lastCoverByte rest x with
          | none =>
              refine ⟨byteOf (entryWord e) (x - entryAddr e), ?_⟩
              have hhead : lastCoverByte (e :: rest) x =
                  (if coversEntry e x then some (byteOf (entryWord e) (x - entryAddr e))
                   else none) := by
                simp only [lastCoverByte, hlast]
              rw [hhead, if_pos hcov]
          | some v => exact ⟨v, by simp [lastCoverByte, hlast]⟩
      | inr hrest =>
          obtain ⟨v, hv⟩ := ih ⟨e, hrest, hcov⟩
          exact ⟨v, by simp [lastCoverByte, hv]⟩

-- Python: replay byte comes from a covering entry with last-writer priority
theorem exists_of_lastCoverByte_some {entries : List Entry} {x v : Nat}
    (h : lastCoverByte entries x = some v) :
    ∃ e ∈ entries, coversEntry e x ∧ v = byteOf (entryWord e) (x - entryAddr e) := by
  induction entries with
  | nil => simp [lastCoverByte] at h
  | cons a rest ih =>
      cases hlast : lastCoverByte rest x with
      | none =>
          have hhead : lastCoverByte (a :: rest) x =
              (if coversEntry a x then some (byteOf (entryWord a) (x - entryAddr a))
               else none) := by
            simp only [lastCoverByte, hlast]
          rw [hhead] at h
          by_cases hc : coversEntry a x
          · rw [if_pos hc] at h
            exact ⟨a, List.mem_cons_self, hc, (Option.some.inj h).symm⟩
          · rw [if_neg hc] at h
            simp at h
      | some u =>
          have hhead : lastCoverByte (a :: rest) x = some u := by
            simp only [lastCoverByte, hlast]
          rw [hhead] at h
          have huv : u = v := Option.some.inj h
          subst huv
          obtain ⟨e, he, hcov, hbyte⟩ := ih hlast
          exact ⟨e, List.mem_cons_of_mem a he, hcov, hbyte⟩

-- Python: restore ordering writes ++ reads: reads override earlier writes
theorem lastCoverByte_append_of_exists {w r : List Entry} {x : Nat}
    (h : ∃ e ∈ r, coversEntry e x) :
    lastCoverByte (w ++ r) x = lastCoverByte r x := by
  induction w with
  | nil => rfl
  | cons a w ih =>
      obtain ⟨v, hv⟩ := lastCoverByte_ne_none_of_exists h
      have h1 : lastCoverByte ((a :: w) ++ r) x = some v := by
        show lastCoverByte (a :: (w ++ r)) x = some v
        simp only [lastCoverByte, ih, hv]
      rw [h1, hv]

-- Python: bench._restore_state_addrs: restore reads see original initial bytes
theorem applyEntries_writes_then_reads {writes reads : List Entry} {mem : Mem} {x : Nat}
    {e0 : Entry}
    (he0 : e0 ∈ reads) (hcov0 : coversEntry e0 x)
    (hcons : ∀ e ∈ reads, coversEntry e x →
      byteOf (entryWord e) (x - entryAddr e) = byteOf (entryWord e0) (x - entryAddr e0)) :
    applyEntries mem (writes ++ reads) x = byteOf (entryWord e0) (x - entryAddr e0) := by
  obtain ⟨v, hv⟩ := lastCoverByte_ne_none_of_exists ⟨e0, he0, hcov0⟩
  have happ := lastCoverByte_append_of_exists (w := writes) (r := reads) (x := x) ⟨e0, he0, hcov0⟩
  obtain ⟨e1, he1reads, hcov1, he1byte⟩ := exists_of_lastCoverByte_some hv
  rw [applyEntries_byte, happ, hv]
  show v = byteOf (entryWord e0) (x - entryAddr e0)
  rw [he1byte]
  exact hcons e1 he1reads hcov1

-- Python: bench._per_iter_data val_col: exact-address 8-byte slot lookup
def lastExactWord : List Entry → Nat → Option Nat
  | [], _ => none
  | e :: rest, a =>
      match lastExactWord rest a with
      | some v => some v
      | none => if entryAddr e = a then some (entryWord e) else none

-- Python: any entry at exact slot address -> slot word exists
theorem lastExactWord_ne_none_of_exists {entries : List Entry} {a : Nat}
    (h : ∃ e ∈ entries, entryAddr e = a) : ∃ v, lastExactWord entries a = some v := by
  induction entries with
  | nil =>
      obtain ⟨e, he, _⟩ := h
      simp at he
  | cons b rest ih =>
      obtain ⟨e, he, haddr⟩ := h
      cases List.mem_cons.mp he with
      | inl heq =>
          subst heq
          cases hlast : lastExactWord rest a with
          | none =>
              refine ⟨entryWord e, ?_⟩
              have hhead : lastExactWord (e :: rest) a =
                  (if entryAddr e = a then some (entryWord e) else none) := by
                simp only [lastExactWord, hlast]
              rw [hhead, if_pos haddr]
          | some v => exact ⟨v, by simp [lastExactWord, hlast]⟩
      | inr hrest =>
          obtain ⟨v, hv⟩ := ih ⟨e, hrest, haddr⟩
          exact ⟨v, by simp [lastExactWord, hv]⟩

-- Python: slot word comes from the last exact-address entry
theorem exists_of_lastExactWord_some {entries : List Entry} {a v : Nat}
    (h : lastExactWord entries a = some v) :
    ∃ e ∈ entries, entryAddr e = a ∧ entryWord e = v := by
  induction entries with
  | nil => simp [lastExactWord] at h
  | cons b rest ih =>
      cases hlast : lastExactWord rest a with
      | none =>
          have hhead : lastExactWord (b :: rest) a =
              (if entryAddr b = a then some (entryWord b) else none) := by
            simp only [lastExactWord, hlast]
          rw [hhead] at h
          by_cases hc : entryAddr b = a
          · rw [if_pos hc] at h
            exact ⟨b, List.mem_cons_self, hc, Option.some.inj h⟩
          · rw [if_neg hc] at h
            simp at h
      | some u =>
          have hhead : lastExactWord (b :: rest) a = some u := by
            simp only [lastExactWord, hlast]
          rw [hhead] at h
          have huv : u = v := Option.some.inj h
          subst huv
          obtain ⟨e, he, haddr, hword⟩ := ih hlast
          exact ⟨e, List.mem_cons_of_mem b he, haddr, hword⟩

-- Python: slot writes ++ reads: later exact slot entries win
theorem lastExactWord_append_of_exists {w r : List Entry} {a : Nat}
    (h : ∃ e ∈ r, entryAddr e = a) :
    lastExactWord (w ++ r) a = lastExactWord r a := by
  induction w with
  | nil => rfl
  | cons b w ih =>
      obtain ⟨v, hv⟩ := lastExactWord_ne_none_of_exists h
      have h1 : lastExactWord ((b :: w) ++ r) a = some v := by
        show lastExactWord (b :: (w ++ r)) a = some v
        simp only [lastExactWord, ih, hv]
      rw [h1, hv]

-- Python: bench._slot_columns / _fill_evict_tables slot value
-- movabs r11, <values>
-- mov rax, [r11 + r8*8]
-- movabs r11, <addr>
-- mov [r11], rax
def slotWord (entries : List Entry) (a : Nat) : Nat :=
  (lastExactWord entries a).getD 0

-- Python: bench._restore_state_addrs: read slot observes initial value
theorem slotWord_writes_then_reads {writes reads : List Entry} {a : Nat} {e0 : Entry}
    (he0 : e0 ∈ reads) (ha : entryAddr e0 = a)
    (hcons : ∀ e ∈ reads, entryAddr e = a → ∀ i, i < entryLen e0 →
      byteOf (entryWord e) i = byteOf (entryWord e0) i)
    {i : Nat} (hi : i < entryLen e0) :
    byteOf (slotWord (writes ++ reads) a) i = byteOf (entryWord e0) i := by
  obtain ⟨v, hv⟩ := lastExactWord_ne_none_of_exists ⟨e0, he0, ha⟩
  have happ := lastExactWord_append_of_exists (w := writes) (r := reads) (a := a) ⟨e0, he0, ha⟩
  obtain ⟨e1, he1reads, he1addr, he1word⟩ := exists_of_lastExactWord_some hv
  have hslot : slotWord (writes ++ reads) a = entryWord e1 := by
    rw [slotWord, happ, hv, ← he1word]
    rfl
  rw [hslot]
  exact hcons e1 he1reads he1addr i hi

-- Python: bench._per_iter_data slotEntry = (addr, 8, value)
def slotEntry (slot : Nat → Nat) (w : Nat) : Entry :=
  (w, 8, slot w)

-- Python: bench._build_loop_asm inter_reload restore sequence
-- movabs r11, <values>
-- mov rax, [r11 + r8*8]
-- movabs r11, <addr>
-- mov [r11], rax
def replayImage (mem : Mem) (S : List Nat) (slot : Nat → Nat) : Mem :=
  applyEntries mem (S.map (slotEntry slot))

-- Python: bench._per_iter_data initial value table
-- movabs r11, <values>
-- mov rax, [r11 + r8*8]
-- movabs r11, <addr>
-- mov [r11], rax
def initialImage (W : List Nat) (slot : Nat → Nat) : Mem :=
  applyEntries (fun _ => 0) (W.map (slotEntry slot))

-- Python: bench._restore_state_addrs: unique max slot covering byte x
theorem exists_max_cover (W : List Nat) (x : Nat) :
    (∃ w ∈ W, w ≤ x ∧ x < w + 8) →
    ∃ m ∈ W, (m ≤ x ∧ x < m + 8) ∧ ∀ w ∈ W, w ≤ x ∧ x < w + 8 → w ≤ m := by
  induction W with
  | nil =>
      intro h
      obtain ⟨w, hw, _⟩ := h
      simp at hw
  | cons a rest ih =>
      intro h
      by_cases hrest : ∃ w ∈ rest, w ≤ x ∧ x < w + 8
      · obtain ⟨m, hm, hmcov, hmmax⟩ := ih hrest
        by_cases hacov : a ≤ x ∧ x < a + 8
        · by_cases ham : a ≤ m
          · refine ⟨m, List.mem_cons_of_mem a hm, hmcov, ?_⟩
            intro w hw hwc
            cases List.mem_cons.mp hw with
            | inl heq => omega
            | inr hrestmem => exact hmmax w hrestmem hwc
          · have hlt : m < a := by omega
            refine ⟨a, List.mem_cons_self, hacov, ?_⟩
            intro w hw hwc
            cases List.mem_cons.mp hw with
            | inl heq => omega
            | inr hrestmem =>
                have hle := hmmax w hrestmem hwc
                omega
        · refine ⟨m, List.mem_cons_of_mem a hm, hmcov, ?_⟩
          intro w hw hwc
          cases List.mem_cons.mp hw with
          | inl heq =>
              subst heq
              exact absurd hwc hacov
          | inr hrestmem => exact hmmax w hrestmem hwc
      · obtain ⟨w, hw, hwc⟩ := h
        cases List.mem_cons.mp hw with
        | inl heq =>
            subst heq
            refine ⟨w, List.mem_cons_self, hwc, ?_⟩
            intro w' hw' hwc'
            cases List.mem_cons.mp hw' with
            | inl heq' => omega
            | inr hrestmem => exact absurd ⟨w', hrestmem, hwc'⟩ hrest
        | inr hrestmem => exact absurd ⟨w, hrestmem, hwc⟩ hrest

-- Python: last-writer byte in a sorted slot map
theorem lastCoverByte_map_slotEntry_of_max (L : List Nat) (slot : Nat → Nat) (x m : Nat) :
    L.Pairwise (· < ·) → m ∈ L →
    (∀ w ∈ L, w ≤ x ∧ x < w + 8 → w ≤ m) → (m ≤ x ∧ x < m + 8) →
    lastCoverByte (L.map (slotEntry slot)) x = some (byteOf (slot m) (x - m)) := by
  induction L with
  | nil =>
      intro _ hmem _ _
      simp at hmem
  | cons a rest ih =>
      intro hpair hmem hmax hcov
      obtain ⟨hhead, htailpair⟩ := List.pairwise_cons.mp hpair
      by_cases ham : a = m
      · subst ham
        have hnone : lastCoverByte (rest.map (slotEntry slot)) x = none := by
          apply lastCoverByte_eq_none
          intro e he hcov_e
          obtain ⟨w, hwrest, rfl⟩ := List.mem_map.mp he
          have hwL : w ∈ a :: rest := List.mem_cons_of_mem a hwrest
          have hgt : a < w := hhead w hwrest
          have hle : w ≤ a := hmax w hwL hcov_e
          omega
        have hc : coversEntry (slotEntry slot a) x := hcov
        have hhead : lastCoverByte ((a :: rest).map (slotEntry slot)) x =
            (if coversEntry (slotEntry slot a) x then
              some (byteOf (entryWord (slotEntry slot a)) (x - entryAddr (slotEntry slot a)))
             else none) := by
          simp only [List.map_cons, lastCoverByte, hnone]
        rw [hhead, if_pos hc]
        rfl
      · have hmrest : m ∈ rest := by
          cases List.mem_cons.mp hmem with
          | inl heq => exact absurd heq.symm ham
          | inr hrest => exact hrest
        have hmaxrest : ∀ w ∈ rest, w ≤ x ∧ x < w + 8 → w ≤ m :=
          fun w hw hwc => hmax w (List.mem_cons_of_mem a hw) hwc
        have hrest_byte := ih htailpair hmrest hmaxrest hcov
        simp only [List.map_cons, lastCoverByte, hrest_byte]

-- Python: bench._restore_state_addrs overlapping packed-neighbour closure
inductive Chain (W : List Nat) : Nat → Nat → Prop
  | refl (a : Nat) : Chain W a a
  | step {a b c : Nat} : Chain W a b → b ∈ W → c ∈ W → b < c + 8 → c < b + 8 → Chain W a c

-- Python: bench._restore_state_addrs read/write intervals = (addr, length)
abbrev Interval := Nat × Nat

-- Python: addr <= x < addr + length
abbrev inInterval (iv : Interval) (x : Nat) : Prop :=
  iv.1 ≤ x ∧ x < iv.1 + iv.2

-- Python: overlap test a.addr < b.addr + b.len and b.addr < a.addr + a.len
abbrev intervalsOverlap (a b : Interval) : Prop :=
  a.1 < b.1 + b.2 ∧ b.1 < a.1 + a.2

-- Python: bench._restore_state_addrs restore closure for overlapping slots
-- movabs r11, <values>
-- mov rax, [r11 + r8*8]
-- movabs r11, <addr>
-- mov [r11], rax
theorem replay_eq_initial_on_reads {W S : List Nat} {slot : Nat → Nat}
    {reads writes : List Interval} {seed explicit : List Nat} {mem : Mem}
    (hpairW : W.Pairwise (· < ·)) (hpairS : S.Pairwise (· < ·))
    (hSdef : ∀ w, w ∈ S ↔ w ∈ W ∧ ∃ t ∈ seed, Chain W t w)
    (hreadW : ∀ r ∈ reads, r.1 ∈ W) (hreadLen : ∀ r ∈ reads, r.2 ≤ 8)
    (hseed : ∀ r ∈ reads, r.1 ∈ W →
      ((∃ w ∈ writes, intervalsOverlap r w) ∨ r.1 ∈ explicit) → r.1 ∈ seed)
    (hmem : ∀ x, (∃ r ∈ reads, inInterval r x) → (∀ w ∈ writes, ¬inInterval w x) →
      (∃ w ∈ W, w ≤ x ∧ x < w + 8) → mem x = initialImage W slot x)
    {r : Interval} (hr : r ∈ reads) {x : Nat} (hx : inInterval r x)
    (hcovx : ∃ w ∈ W, w ≤ x ∧ x < w + 8) :
    replayImage mem S slot x = initialImage W slot x := by
  obtain ⟨m, hmW, hmcov, hmmax⟩ := exists_max_cover W x hcovx
  have hinit : initialImage W slot x = byteOf (slot m) (x - m) := by
    rw [initialImage, applyEntries_byte,
      lastCoverByte_map_slotEntry_of_max W slot x m hpairW hmW hmmax hmcov]
    rfl
  have hreplay_of_memS : m ∈ S → replayImage mem S slot x = byteOf (slot m) (x - m) := by
    intro hmS
    have hmaxS : ∀ w ∈ S, w ≤ x ∧ x < w + 8 → w ≤ m :=
      fun w hw hwc => hmmax w ((hSdef w).mp hw).1 hwc
    rw [replayImage, applyEntries_byte,
      lastCoverByte_map_slotEntry_of_max S slot x m hpairS hmS hmaxS hmcov]
    rfl
  by_cases hchanged : ∃ w ∈ writes, inInterval w x
  · obtain ⟨w, hwW, hwx⟩ := hchanged
    have hr1 : r.1 ≤ x := hx.1
    have hr2 : x < r.1 + r.2 := hx.2
    have hw1 : w.1 ≤ x := hwx.1
    have hw2 : x < w.1 + w.2 := hwx.2
    have hover : intervalsOverlap r w := ⟨by omega, by omega⟩
    have hrseed : r.1 ∈ seed :=
      hseed r hr (hreadW r hr) (Or.inl ⟨w, hwW, hover⟩)
    have hrlen : r.2 ≤ 8 := hreadLen r hr
    have hchain : Chain W r.1 m :=
      Chain.step (Chain.refl r.1) (hreadW r hr) hmW (by omega) (by omega)
    have hmS : m ∈ S := (hSdef m).mpr ⟨hmW, r.1, hrseed, hchain⟩
    rw [hreplay_of_memS hmS, hinit]
  · by_cases hScov : ∃ s ∈ S, s ≤ x ∧ x < s + 8
    · obtain ⟨s, hsS, hscov⟩ := hScov
      obtain ⟨hsW, t, htseed, hchainTS⟩ := (hSdef s).mp hsS
      have hs1 : s ≤ x := hscov.1
      have hs2 : x < s + 8 := hscov.2
      have hm1 : m ≤ x := hmcov.1
      have hm2 : x < m + 8 := hmcov.2
      have hchainTM : Chain W t m :=
        Chain.step hchainTS hsW hmW (by omega) (by omega)
      have hmS : m ∈ S := (hSdef m).mpr ⟨hmW, t, htseed, hchainTM⟩
      rw [hreplay_of_memS hmS, hinit]
    · have hnone : lastCoverByte (S.map (slotEntry slot)) x = none := by
        apply lastCoverByte_eq_none
        intro e he hcov_e
        obtain ⟨s, hsS, rfl⟩ := List.mem_map.mp he
        have hscov : s ≤ x ∧ x < s + 8 := hcov_e
        exact hScov ⟨s, hsS, hscov⟩
      have hrep : replayImage mem S slot x = mem x := by
        rw [replayImage, applyEntries_byte, hnone]
        rfl
      rw [hrep]
      exact hmem x ⟨r, hr, hx⟩ (fun w hw hwx => hchanged ⟨w, hw, hwx⟩) hcovx

-- Python: bench._build_loop_asm repeat/inter_reload: target then restore
-- call rax
-- movabs r11, <values>
-- mov rax, [r11 + r8*8]
-- movabs r11, <addr>
-- mov [r11], rax
-- call rax
def copyInput (target rst : Mem → Mem) (initial : Mem) : Nat → Mem
  | 0 => initial
  | (n + 1) => rst (target (copyInput target rst initial n))

-- Python: repeated target + restore keeps initial read slots
theorem copyInput_reads_eq_initial {target rst : Mem → Mem} {initialMem : Mem}
    {reads writes : List Interval} {W : List Nat}
    (htarget : ∀ (mem : Mem) (x : Nat), (∀ w ∈ writes, ¬inInterval w x) →
      target mem x = mem x)
    (hrst : ∀ mem, (∀ x, (∃ r ∈ reads, inInterval r x) →
        (∀ w ∈ writes, ¬inInterval w x) → (∃ w ∈ W, w ≤ x ∧ x < w + 8) →
        mem x = initialMem x) →
      ∀ x, (∃ r ∈ reads, inInterval r x) → (∃ w ∈ W, w ≤ x ∧ x < w + 8) →
        rst mem x = initialMem x)
    (n : Nat) :
    ∀ x, (∃ r ∈ reads, inInterval r x) → (∃ w ∈ W, w ≤ x ∧ x < w + 8) →
      copyInput target rst initialMem n x = initialMem x := by
  induction n with
  | zero =>
      intro x _ _
      rfl
  | succ n ih =>
      intro x hx hcov
      have hmem : ∀ y, (∃ r ∈ reads, inInterval r y) →
          (∀ w ∈ writes, ¬inInterval w y) → (∃ w ∈ W, w ≤ y ∧ y < w + 8) →
          target (copyInput target rst initialMem n) y = initialMem y := by
        intro y hy hyw hycov
        rw [htarget _ y hyw]
        exact ih y hy hycov
      exact hrst _ hmem x hx hcov

-- Python: target output depends only on initial read slots
theorem copy_outputs_eq_initial {target rst : Mem → Mem} {initialMem : Mem}
    {reads : List Interval} {W : List Nat}
    (hcopies : ∀ n x, (∃ r ∈ reads, inInterval r x) →
      (∃ w ∈ W, w ≤ x ∧ x < w + 8) → copyInput target rst initialMem n x = initialMem x)
    (hreadsOnly : ∀ m1 m2 : Mem,
      (∀ x, (∃ r ∈ reads, inInterval r x) → (∃ w ∈ W, w ≤ x ∧ x < w + 8) →
        m1 x = m2 x) → target m1 = target m2)
    (n : Nat) :
    target (copyInput target rst initialMem n) = target initialMem :=
  hreadsOnly _ _ (fun x hx hcov => hcopies n x hx hcov)

-- Python: copyInput n + 1 = rst(target(copyInput n))
theorem copyInput_succ (target rst : Mem → Mem) (initial : Mem) (n : Nat) :
    copyInput target rst initial (n + 1)
      = rst (target (copyInput target rst initial n)) := rfl

-- Python: copyInput 0 = initial
theorem copyInput_zero (target rst : Mem → Mem) (initial : Mem) :
    copyInput target rst initial 0 = initial := rfl

-- Python: base case of copyInput reads invariant
theorem copyInput_reads_eq_initial_zero
    {target rst : Mem → Mem} {initialMem : Mem}
    {reads : List Interval} {W : List Nat}
    {x : Nat} (_hx : ∃ r ∈ reads, inInterval r x)
    (_hcov : ∃ w ∈ W, w ≤ x ∧ x < w + 8) :
    copyInput target rst initialMem 0 x = initialMem x := by
  rfl

-- Python: inductive step of copyInput reads invariant
theorem copyInput_reads_succ
    {target rst : Mem → Mem} {initialMem : Mem}
    {reads writes : List Interval} {W : List Nat}
    (htarget : ∀ (mem : Mem) (x : Nat), (∀ w ∈ writes, ¬inInterval w x) →
      target mem x = mem x)
    (hrst : ∀ mem, (∀ x, (∃ r ∈ reads, inInterval r x) →
        (∀ w ∈ writes, ¬inInterval w x) → (∃ w ∈ W, w ≤ x ∧ x < w + 8) →
        mem x = initialMem x) →
      ∀ x, (∃ r ∈ reads, inInterval r x) → (∃ w ∈ W, w ≤ x ∧ x < w + 8) →
        rst mem x = initialMem x)
    (n : Nat) :
    ∀ x, (∃ r ∈ reads, inInterval r x) → (∃ w ∈ W, w ≤ x ∧ x < w + 8) →
      copyInput target rst initialMem (n + 1) x = initialMem x := by
  intro x hx hcov
  rw [copyInput_succ]
  apply hrst
  intro y hy hyw hycov
  rw [htarget _ y hyw]
  exact copyInput_reads_eq_initial htarget hrst n y hy hycov
  exact hx
  exact hcov

-- Python: Chain helpers model restore closure steps
theorem Chain.refl' {W : List Nat} (a : Nat) : Chain W a a := Chain.refl a

-- Python: one overlapping packed-neighbour step
theorem Chain.step'
    {W : List Nat} {a b c : Nat}
    (hab : Chain W a b) (hb : b ∈ W) (hc : c ∈ W)
    (hbc : b < c + 8) (hcb : c < b + 8) : Chain W a c :=
  Chain.step hab hb hc hbc hcb

-- Python: closure is transitive
theorem Chain.trans {W : List Nat} {a b c : Nat}
    (hab : Chain W a b) (hbc : Chain W b c) : Chain W a c := by
  induction hbc generalizing a with
  | refl => exact hab
  | step _ hb hc hbc hcb ih =>
      exact Chain.step (ih hab) hb hc hbc hcb

-- Python: append one overlapping neighbour to a chain
theorem Chain.tail
    {W : List Nat} {a b c : Nat}
    (hab : Chain W a b) (hb : b ∈ W) (hc : c ∈ W)
    (hbc : b < c + 8) (hcb : c < b + 8) : Chain W a c := by
  exact Chain.trans hab (Chain.step (Chain.refl b) hb hc hbc hcb)

-- Python: slotEntry fields = (addr, 8, word)
theorem slotEntry_addr (slot : Nat → Nat) (w : Nat) :
    entryAddr (slotEntry slot w) = w := rfl

-- Python: entryLen (slotEntry slot w) = 8
theorem slotEntry_len (slot : Nat → Nat) (w : Nat) :
    entryLen (slotEntry slot w) = 8 := rfl

-- Python: entryWord (slotEntry slot w) = slot w
theorem slotEntry_word (slot : Nat → Nat) (w : Nat) :
    entryWord (slotEntry slot w) = slot w := rfl

-- Python: applyEntries (a ++ b) = applyEntries (applyEntries a) b
theorem applyEntries_append (mem : Mem) (a b : List Entry) :
    applyEntries mem (a ++ b) = applyEntries (applyEntries mem a) b := by
  simp [applyEntries, List.foldl_append]

-- Python: replayImage consumes slots in order
theorem replayImage_succ (mem : Mem) (S : List Nat) (slot : Nat → Nat)
    (w : Nat) :
    replayImage mem (w :: S) slot = replayImage (storeEntry mem (slotEntry slot w)) S slot := by
  rfl

-- Python: bench._restore_state_addrs: 8-byte packed slots overlap within 7 bytes
theorem overlap_packed_neighbour (a b : Nat) (h : a < b + 8 ∧ b < a + 8) :
    b ≤ a + 7 ∧ a ≤ b + 7 := by
  omega

-- Python: bench._build_loop_asm target writes before restore
-- call rax
-- movabs r11, <values>
-- mov rax, [r11 + r8*8]
-- movabs r11, <addr>
-- mov [r11], rax
-- call rax
def writeTarget (writes : List Interval) (mem : Mem) : Mem :=
  fun x => if ∃ w ∈ writes, inInterval w x then 0 else mem x

-- Python: target leaves addresses outside write intervals unchanged
theorem writeTarget_unchanged_outside_writes (writes : List Interval) (mem : Mem)
    (x : Nat) (h : ∀ w ∈ writes, ¬inInterval w x) :
    writeTarget writes mem x = mem x := by
  unfold writeTarget
  by_cases hcover : ∃ w ∈ writes, inInterval w x
  · obtain ⟨w, hw, hx⟩ := hcover
    exact absurd hx (h w hw)
  · rw [if_neg hcover]

-- Python: bench._build_loop_asm inter_reload = restore + prime + reload
-- call rax
-- movabs r11, <values>
-- mov rax, [r11 + r8*8]
-- movabs r11, <addr>
-- mov [r11], rax
-- call rax
theorem repeated_target_with_restore_observes_initial
    {W S : List Nat} {slot : Nat → Nat}
    {reads writes : List Interval} {seed explicit : List Nat}
    (hpairW : W.Pairwise (· < ·)) (hpairS : S.Pairwise (· < ·))
    (hSdef : ∀ w, w ∈ S ↔ w ∈ W ∧ ∃ t ∈ seed, Chain W t w)
    (hreadW : ∀ r ∈ reads, r.1 ∈ W) (hreadLen : ∀ r ∈ reads, r.2 ≤ 8)
    (hseed : ∀ r ∈ reads, r.1 ∈ W →
      ((∃ w ∈ writes, intervalsOverlap r w) ∨ r.1 ∈ explicit) → r.1 ∈ seed)
    (n : Nat) :
    ∀ x, (∃ r ∈ reads, inInterval r x) →
      (∃ w ∈ W, w ≤ x ∧ x < w + 8) →
      copyInput (writeTarget writes) (fun m => replayImage m S slot)
        (initialImage W slot) n x = initialImage W slot x := by
  intro x hx hcov
  refine copyInput_reads_eq_initial (target := writeTarget writes)
    (rst := fun m => replayImage m S slot)
    (initialMem := fun y => initialImage W slot y)
    (reads := reads) (writes := writes) (W := W) ?_ ?_ n x hx hcov
  · intro m y hy
    exact writeTarget_unchanged_outside_writes writes m y hy
  · intro m hm y hy hycov
    obtain ⟨r, hr, hrint⟩ := hy
    exact replay_eq_initial_on_reads hpairW hpairS hSdef hreadW hreadLen hseed
      (fun z hz hzw hzcov => hm z hz hzw hzcov) hr hrint hycov

-- Python: writeTarget outside [100, 104) leaves memory unchanged
example : writeTarget [((100, 4) : Interval)] (fun _ => 7) 104 = 7 := by
  apply writeTarget_unchanged_outside_writes
  intro w hw hx
  simp only [List.mem_singleton] at hw
  subst hw
  unfold inInterval at hx
  omega

end HarnessMemory
