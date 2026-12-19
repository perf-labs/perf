namespace HarnessLayout

def alignUp (a align : Nat) : Nat :=
  if align = 0 then a else ((a + align - 1) / align) * align

theorem alignUp_zero (a : Nat) : alignUp a 0 = a := by
  simp [alignUp]

theorem alignUp_pos_eq (a align : Nat) (halign : 0 < align) :
    alignUp a align = ((a + align - 1) / align) * align := by
  unfold alignUp
  have hne : align ≠ 0 := by omega
  simp [hne]

theorem alignUp_ge (a align : Nat) (halign : 0 < align) :
    a ≤ alignUp a align := by
  rw [alignUp_pos_eq a align halign]
  have hdiv := Nat.div_add_mod (a + align - 1) align
  have hmod := Nat.mod_lt (a + align - 1) halign
  have hmul : align * ((a + align - 1) / align)
      = ((a + align - 1) / align) * align := Nat.mul_comm _ _
  rw [hmul] at hdiv
  omega

theorem alignUp_lt_add (a align : Nat) (halign : 0 < align) :
    alignUp a align < a + align := by
  rw [alignUp_pos_eq a align halign]
  have hle := Nat.mul_div_le (a + align - 1) align
  have hmul : align * ((a + align - 1) / align)
      = ((a + align - 1) / align) * align := Nat.mul_comm _ _
  rw [hmul] at hle
  omega

theorem alignUp_padding_lt (a align : Nat) (halign : 0 < align) :
    alignUp a align - a < align := by
  have hge := alignUp_ge a align halign
  have hlt := alignUp_lt_add a align halign
  omega

theorem alignUp_mod_zero (a align : Nat) (halign : 0 < align) :
    alignUp a align % align = 0 := by
  rw [alignUp_pos_eq a align halign, Nat.mul_comm, Nat.mul_mod_right]

theorem alignUp_eq_of_dvd (a align : Nat) (halign : 0 < align)
    (hdvd : align ∣ a) :
    alignUp a align = a := by
  rw [alignUp_pos_eq a align halign]
  obtain ⟨q, rfl⟩ := hdvd
  rw [Nat.mul_comm align q]
  have hdiv : (q * align + align - 1) / align = q := by
    apply Nat.div_eq_of_lt_le
    · omega
    · calc
        q * align + align - 1 < q * align + align := by omega
        _ = (q + 1) * align := by rw [Nat.succ_mul]
  rw [hdiv, Nat.mul_comm]

theorem alignUp_idempotent (a align : Nat) (halign : 0 < align) :
    alignUp (alignUp a align) align = alignUp a align := by
  apply alignUp_eq_of_dvd
  · exact halign
  · exact Nat.dvd_of_mod_eq_zero (alignUp_mod_zero a align halign)

theorem alignUp_zero_align (a : Nat) (halign : 0 < a) :
    alignUp 0 a = 0 := by
  apply alignUp_eq_of_dvd
  · exact halign
  · exact Nat.dvd_zero a

theorem alignUp_small (a align : Nat) (ha : 0 < a) (halign : 0 < align)
    (hle : a ≤ align) :
    alignUp a align = align := by
  have hge := alignUp_ge a align halign
  have hlt := alignUp_lt_add a align halign
  have hmod := alignUp_mod_zero a align halign
  have hdivmod := Nat.div_add_mod (alignUp a align) align
  rw [hmod] at hdivmod
  have hmulcomm : align * (alignUp a align / align)
      = (alignUp a align / align) * align := Nat.mul_comm _ _
  rw [hmulcomm] at hdivmod
  have hqpos : 0 < alignUp a align / align := by
    cases hq : alignUp a align / align with
    | zero =>
        rw [hq] at hdivmod
        simp at hdivmod
        omega
    | succ k => exact Nat.succ_pos k
  have hquot : alignUp a align / align = 1 := by
    apply Nat.div_eq_of_lt_le
    · have : align * 1 ≤ align * (alignUp a align / align) := by
        apply Nat.mul_le_mul_left
        exact hqpos
      rw [Nat.mul_one] at this
      omega
    · omega
  rw [hquot] at hdivmod
  simp at hdivmod
  exact hdivmod.symm

def hotPart (threshold : Nat) : List Nat → List Nat
  | [] => []
  | x :: rest =>
      if threshold ≤ x then x :: hotPart threshold rest
      else hotPart threshold rest

def coldPart (threshold : Nat) : List Nat → List Nat
  | [] => []
  | x :: rest =>
      if threshold ≤ x then coldPart threshold rest
      else x :: coldPart threshold rest

theorem hotPart_append (threshold : Nat) :
    ∀ a b : List Nat,
      hotPart threshold (a ++ b) = hotPart threshold a ++ hotPart threshold b := by
  intro a
  induction a with
  | nil =>
      intro b
      simp [hotPart]
  | cons x rest ih =>
      intro b
      by_cases h : threshold ≤ x
      · simp [hotPart, h, ih]
      · simp [hotPart, h, ih]

theorem coldPart_append (threshold : Nat) :
    ∀ a b : List Nat,
      coldPart threshold (a ++ b) = coldPart threshold a ++ coldPart threshold b := by
  intro a
  induction a with
  | nil =>
      intro b
      simp [coldPart]
  | cons x rest ih =>
      intro b
      by_cases h : threshold ≤ x
      · simp [coldPart, h, ih]
      · simp [coldPart, h, ih]

theorem partition_length (threshold : Nat) :
    ∀ values : List Nat,
      (hotPart threshold values).length + (coldPart threshold values).length
        = values.length := by
  intro values
  induction values with
  | nil => simp [hotPart, coldPart]
  | cons x rest ih =>
      by_cases h : threshold ≤ x
      · simp [hotPart, coldPart, h]
        omega
      · simp [hotPart, coldPart, h]
        omega

theorem hotPart_mem_iff (threshold x : Nat) :
    ∀ values : List Nat,
      x ∈ hotPart threshold values ↔ x ∈ values ∧ threshold ≤ x := by
  intro values
  induction values with
  | nil => simp [hotPart]
  | cons a rest ih =>
      unfold hotPart
      by_cases h : threshold ≤ a
      · rw [if_pos h]
        rw [List.mem_cons, ih, List.mem_cons]
        constructor
        · intro hx
          cases hx with
          | inl heq =>
              refine ⟨Or.inl heq, ?_⟩
              rw [heq]
              exact h
          | inr hrest =>
              exact ⟨Or.inr hrest.1, hrest.2⟩
        · intro hx
          cases hx.1 with
          | inl heq => exact Or.inl heq
          | inr hmem => exact Or.inr ⟨hmem, hx.2⟩
      · rw [if_neg h]
        rw [ih, List.mem_cons]
        constructor
        · intro hx
          exact ⟨Or.inr hx.1, hx.2⟩
        · intro hx
          cases hx.1 with
          | inl heq =>
              rw [heq] at hx
              exact absurd hx.2 h
          | inr hmem =>
              exact ⟨hmem, hx.2⟩

theorem coldPart_mem_iff (threshold x : Nat) :
    ∀ values : List Nat,
      x ∈ coldPart threshold values ↔ x ∈ values ∧ ¬threshold ≤ x := by
  intro values
  induction values with
  | nil => simp [coldPart]
  | cons a rest ih =>
      unfold coldPart
      by_cases h : threshold ≤ a
      · rw [if_pos h]
        rw [ih, List.mem_cons]
        constructor
        · intro hx
          exact ⟨Or.inr hx.1, hx.2⟩
        · intro hx
          cases hx.1 with
          | inl heq =>
              rw [heq] at hx
              exact absurd h hx.2
          | inr hmem =>
              exact ⟨hmem, hx.2⟩
      · rw [if_neg h]
        rw [List.mem_cons, ih, List.mem_cons]
        constructor
        · intro hx
          cases hx with
          | inl heq =>
              refine ⟨Or.inl heq, ?_⟩
              rw [heq]
              exact h
          | inr hrest =>
              exact ⟨Or.inr hrest.1, hrest.2⟩
        · intro hx
          cases hx.1 with
          | inl heq => exact Or.inl heq
          | inr hmem => exact Or.inr ⟨hmem, hx.2⟩

theorem partition_covers (threshold x : Nat) (values : List Nat)
    (hx : x ∈ values) :
    x ∈ hotPart threshold values ∨ x ∈ coldPart threshold values := by
  by_cases h : threshold ≤ x
  · left
    exact (hotPart_mem_iff threshold x values).mpr ⟨hx, h⟩
  · right
    exact (coldPart_mem_iff threshold x values).mpr ⟨hx, h⟩

theorem partition_no_overlap (threshold x : Nat) (values : List Nat)
    (hh : x ∈ hotPart threshold values)
    (hc : x ∈ coldPart threshold values) :
    False := by
  have hge := ((hotPart_mem_iff threshold x values).mp hh).2
  have hlt := ((coldPart_mem_iff threshold x values).mp hc).2
  exact hlt hge

theorem hotPart_subsequence (threshold : Nat) :
    ∀ values : List Nat,
      ∀ x : Nat, x ∈ hotPart threshold values → x ∈ values := by
  intro values x hx
  exact ((hotPart_mem_iff threshold x values).mp hx).1

theorem coldPart_subsequence (threshold : Nat) :
    ∀ values : List Nat,
      ∀ x : Nat, x ∈ coldPart threshold values → x ∈ values := by
  intro values x hx
  exact ((coldPart_mem_iff threshold x values).mp hx).1

theorem hotPart_hot_only (threshold : Nat) (values : List Nat) :
    ∀ x : Nat, x ∈ hotPart threshold values → threshold ≤ x := by
  intro x hx
  exact ((hotPart_mem_iff threshold x values).mp hx).2

theorem coldPart_cold_only (threshold : Nat) (values : List Nat) :
    ∀ x : Nat, x ∈ coldPart threshold values → ¬threshold ≤ x := by
  intro x hx
  exact ((coldPart_mem_iff threshold x values).mp hx).2

end HarnessLayout
