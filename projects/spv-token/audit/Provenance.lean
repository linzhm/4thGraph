/-
  This finite model is an audit aid, not a proof about compiled Script.
-/
namespace TokenProvenance

inductive TransactionId where
  | genesis | mint | transfer | feeSpend | merge
  deriving DecidableEq

inductive Outpoint where
  | issuanceAnchor | feeChange | minted | transferred | feeDescendant | merged
  deriving DecidableEq

def creator : Outpoint → TransactionId
  | .issuanceAnchor => .genesis
  | .feeChange => .genesis
  | .minted => .mint
  | .transferred => .transfer
  | .feeDescendant => .feeSpend
  | .merged => .merge

/-- `consumes child parent` abstracts an actual input's referenced outpoint. -/
inductive Consumes : Outpoint → Outpoint → Prop where
  | issue : Consumes .minted .issuanceAnchor
  | transfer : Consumes .transferred .minted
  | fee : Consumes .feeDescendant .feeChange
  | mergeLeft : Consumes .merged .transferred
  | mergeRight : Consumes .merged .feeDescendant

/-- Transaction ancestry alone is indifferent to the asset role of a vout. -/
inductive BitcoinAncestor : Outpoint → TransactionId → Prop where
  | creator (o : Outpoint) : BitcoinAncestor o (creator o)
  | previous {child parent tx} : Consumes child parent → BitcoinAncestor parent tx → BitcoinAncestor child tx

theorem common_bitcoin_genesis :
    BitcoinAncestor .transferred .genesis ∧ BitcoinAncestor .feeDescendant .genesis := by
  constructor
  · exact BitcoinAncestor.previous Consumes.transfer
      (BitcoinAncestor.previous Consumes.issue (BitcoinAncestor.creator .issuanceAnchor))
  · exact BitcoinAncestor.previous Consumes.fee (BitcoinAncestor.creator .feeChange)

/-- Deliberately equal superficial metadata: not an authority predicate. -/
def appearance : Outpoint → Nat × Nat × Nat
  | .minted => (1, 100, 7)
  | .feeDescendant => (1, 100, 7)
  | _ => (0, 0, 0)

theorem identical_appearance : appearance .minted = appearance .feeDescendant := rfl

/-- These candidate transitions still require provenance for every measured parent. -/
inductive ApprovedCreation : List Outpoint → Outpoint → Prop where
  | transfer : ApprovedCreation [.minted] .transferred
  | merge : ApprovedCreation [.transferred, .feeDescendant] .merged

/-- The issuance root is a single authorized outpoint. Every measured parent
    of an approved transition must already have authenticated asset provenance. -/
inductive AssetOrigin : Outpoint → Prop where
  | issuance : AssetOrigin .minted
  | transition {parents output} : ApprovedCreation parents output →
      (∀ parent, parent ∈ parents → AssetOrigin parent) → AssetOrigin output

theorem legitimate_issuance : AssetOrigin .minted := AssetOrigin.issuance

theorem approved_successor_preserves_origin {parents : List Outpoint} {output : Outpoint}
    (rule : ApprovedCreation parents output)
    (allMeasuredParents : ∀ parent, parent ∈ parents → AssetOrigin parent) :
    AssetOrigin output := AssetOrigin.transition rule allMeasuredParents

theorem fee_descendant_not_asset : ¬ AssetOrigin .feeDescendant := by
  intro origin
  cases origin with
  | transition rule _ => cases rule

theorem one_authenticated_parent_is_insufficient : ¬ AssetOrigin .merged := by
  intro origin
  cases origin with
  | transition rule allParents =>
    cases rule
    exact fee_descendant_not_asset (allParents .feeDescendant (by simp))

end TokenProvenance
