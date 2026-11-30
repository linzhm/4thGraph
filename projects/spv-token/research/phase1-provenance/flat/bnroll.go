// Bounded homogeneous recursion with an intermediate two-parent certificate.
// A receipt carries one native-field digest of its typed opening. Each circuit
// verifies the preceding proof with a constant VK at its specified depth.
package main

import (
	"fmt"
	"math/big"

	"github.com/consensys/gnark-crypto/ecc"
	bnhash "github.com/consensys/gnark-crypto/ecc/bn254/fr/mimc"
	native "github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/constraint"
	"github.com/consensys/gnark/frontend"
	bn "github.com/consensys/gnark/std/algebra/emulated/sw_bn254"
	"github.com/consensys/gnark/std/hash/mimc"
	"github.com/consensys/gnark/std/math/emulated"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

type bnProof = rec.Proof[bn.G1Affine, bn.G2Affine]
type bnVK = rec.VerifyingKey[bn.G1Affine, bn.G2Affine, bn.GTEl]

// All local data is private in this circuit, including the 54 decoded fields
// that were public in the standalone LocalCircuit.
type bnLocal struct {
	Fields          [localWidth]frontend.Variable
	Raw             []frontend.Variable
	Anchor          [][]frontend.Variable
	OwnerY, OutputY []emulated.Element[coord]
	Selected        frontend.Variable
}

func (b *bnLocal) asLocal(stage int) *LocalCircuit {
	return &LocalCircuit{PI: b.Fields, Raw: b.Raw, Parents: b.Anchor, OwnerY: b.OwnerY, OutputY: b.OutputY, stage: stage}
}

type bnPairData struct {
	Context [4]frontend.Variable
	Slots   [2][10]frontend.Variable
}

type bnCircuit struct {
	Digest   frontend.Variable `gnark:",public"`
	Local    []bnLocal
	Pair     []bnPairData
	Parents  []bnProof
	ParentVK bnVK `gnark:"-"`
	stage    string
}

const (
	bnMintTag  = "4GL1/regtest/BN/mint/v1"
	bnPairTag  = "4GL1/regtest/BN/pair/v1"
	bnTokenTag = "4GL1/regtest/BN/token/v1"
)

// Two halves of the producing txid, vout, carrier satoshis, quantity, revision,
// kind, compressed SEC1 prefix and two halves of the owner's x-coordinate.
var bnSlotWidths = [10]int{128, 128, 32, 64, 64, 32, 8, 8, 128, 128}

// Fixed arity per tag. Field order matches slotFields and the receiver's byte
// codec. Context = two LE128 limbs of wire anchor ID, two of asset ID.
func bnWords(tag string, ctx []frontend.Variable, slots ...[]frontend.Variable) []frontend.Variable {
	out := []frontend.Variable{new(big.Int).SetBytes([]byte(tag))}
	out = append(out, ctx...)
	for _, s := range slots {
		out = append(out, s...)
	}
	return out
}
func bnCommit(api frontend.API, words []frontend.Variable) frontend.Variable {
	h, err := mimc.NewMiMC(api)
	if err != nil {
		panic(err)
	}
	h.Write(words...)
	return h.Sum()
}

func bnParents(stage string) (int, error) {
	switch stage {
	case "mint":
		return 0, nil
	case "pair":
		return 2, nil
	case "merge", "next", "roll":
		return 1, nil
	}
	return 0, fmt.Errorf("unknown compact BN stage %q", stage)
}
func bnLocalStage(stage string) int {
	switch stage {
	case "mint":
		return 1
	case "merge":
		return 3
	case "next", "roll":
		return 4
	}
	panic("not a local stage")
}

func bnVerify(api frontend.API, key bnVK, proof bnProof, digest frontend.Variable) error {
	// The child and parent scalar fields are identical. Decompose the native
	// digest canonically (the complete field width with gnark's modulus check)
	// before representing this one public scalar in the emulated verifier.
	f, err := emulated.NewField[bn.ScalarField](api)
	if err != nil {
		return err
	}
	public := rec.Witness[bn.ScalarField]{Public: []emulated.Element[bn.ScalarField]{*f.FromBits(api.ToBinary(digest, api.Compiler().FieldBitLen())...)}}
	v, err := rec.NewVerifier[bn.ScalarField, bn.G1Affine, bn.G2Affine, bn.GTEl](api)
	if err != nil {
		return err
	}
	return v.AssertProof(key, proof, public, rec.WithSubgroupCheck(), rec.WithCompleteArithmetic())
}

func (c *bnCircuit) Define(api frontend.API) error {
	if c.stage == "pair" {
		p := &c.Pair[0]
		for _, v := range p.Context {
			api.ToBinary(v, 128)
		}
		for _, slot := range p.Slots {
			for j, width := range bnSlotWidths {
				api.ToBinary(slot[j], width)
			}
		}
		// In this profile both mints spend slot 0 or 1 of the same anchor.
		// The authenticated leaf messages include the actual coupon index.
		for i := 0; i < 2; i++ {
			parent := bnCommit(api, bnWords(bnMintTag, p.Context[:], []frontend.Variable{i}, p.Slots[i][:]))
			if err := bnVerify(api, c.ParentVK, c.Parents[i], parent); err != nil {
				return err
			}
		}
		sameLo := api.IsZero(api.Sub(p.Slots[0][0], p.Slots[1][0]))
		sameHi := api.IsZero(api.Sub(p.Slots[0][1], p.Slots[1][1]))
		api.AssertIsEqual(api.Mul(sameLo, sameHi), 0)
		api.AssertIsEqual(c.Digest, bnCommit(api, bnWords(bnPairTag, p.Context[:], p.Slots[0][:], p.Slots[1][:])))
		return nil
	}
	l := &c.Local[0]
	if err := l.asLocal(bnLocalStage(c.stage)).Define(api); err != nil {
		return err
	}
	ctx := l.Fields[:4]
	if c.stage == "mint" {
		api.AssertIsEqual(l.Selected, 0)
		api.AssertIsEqual(c.Digest, bnCommit(api, bnWords(bnMintTag, ctx, l.Fields[6:7], l.Fields[34:44])))
		return nil
	}
	var predecessor frontend.Variable
	if c.stage == "merge" {
		// The third signed native fee input is checked separately by LocalCircuit.
		predecessor = bnCommit(api, bnWords(bnPairTag, ctx, l.Fields[4:14], l.Fields[14:24]))
	} else {
		predecessor = bnCommit(api, bnWords(bnTokenTag, ctx, l.Fields[4:14]))
	}
	if err := bnVerify(api, c.ParentVK, c.Parents[0], predecessor); err != nil {
		return err
	}
	api.AssertIsBoolean(l.Selected)
	selected := selectBytes(api, l.Selected, l.Fields[34:44], l.Fields[44:54])
	api.AssertIsEqual(c.Digest, bnCommit(api, bnWords(bnTokenTag, ctx, selected)))
	return nil
}

func bnPrivate(l *LocalCircuit, selected frontend.Variable) bnLocal {
	return bnLocal{Fields: l.PI, Raw: l.Raw, Anchor: l.Parents, OwnerY: l.OwnerY, OutputY: l.OutputY, Selected: selected}
}
func newBNShape(stage string, parentCS constraint.ConstraintSystem, parentVK native.VerifyingKey) (*bnCircuit, error) {
	count, err := bnParents(stage)
	if err != nil {
		return nil, err
	}
	c := &bnCircuit{stage: stage}
	if stage == "pair" {
		c.Pair = make([]bnPairData, 1)
	} else {
		l, err := localShape(stage)
		if err != nil {
			return nil, err
		}
		c.Local = []bnLocal{bnPrivate(l, nil)}
	}
	if count != 0 {
		if parentCS == nil || parentVK == nil || parentCS.Field().Cmp(ecc.BN254.ScalarField()) != 0 || parentVK.CurveID() != ecc.BN254 || parentCS.GetNbPublicVariables() != 2 {
			return nil, fmt.Errorf("expected BN254 predecessor relation with exactly one public digest")
		}
		c.ParentVK, err = rec.ValueOfVerifyingKeyFixed[bn.G1Affine, bn.G2Affine, bn.GTEl](parentVK)
		if err != nil {
			return nil, err
		}
		for i := 0; i < count; i++ {
			c.Parents = append(c.Parents, rec.PlaceholderProof[bn.G1Affine, bn.G2Affine](parentCS))
		}
	}
	return c, nil
}

// The native codec rejects out-of-range integers instead of reducing sender
// data modulo Fr. All valid opening components are at most 128 bits.
func bnOpen(words []frontend.Variable) (*big.Int, error) {
	h := bnhash.NewMiMC()
	for _, v := range words {
		n, ok := new(big.Int).SetString(fmt.Sprint(v), 10)
		if !ok || n.Sign() < 0 || n.Cmp(ecc.BN254.ScalarField()) >= 0 {
			return nil, fmt.Errorf("noncanonical field encoding")
		}
		block := n.FillBytes(make([]byte, 32))
		if _, err := h.Write(block); err != nil {
			return nil, err
		}
	}
	return new(big.Int).SetBytes(h.Sum(nil)), nil
}

// Mint openings also bind the authorized coupon consumed by this output.
func bnReceiveDigest(stage string, d [14]frontend.Variable, coupon uint32) (*big.Int, error) {
	for i, v := range d {
		width := 128
		if i >= 4 {
			width = bnSlotWidths[i-4]
		}
		n, ok := new(big.Int).SetString(fmt.Sprint(v), 10)
		if !ok || n.Sign() < 0 || n.BitLen() > width {
			return nil, fmt.Errorf("invalid descriptor width at %d", i)
		}
	}
	if stage == "mint" {
		if coupon > 1 {
			return nil, fmt.Errorf("invalid issuance slot")
		}
		return bnOpen(bnWords(bnMintTag, d[:4], []frontend.Variable{coupon}, d[4:]))
	}
	if stage == "merge" || stage == "next" || stage == "roll" {
		return bnOpen(bnWords(bnTokenTag, d[:4], d[4:]))
	}
	return nil, fmt.Errorf("expected a token output stage")
}
func bnExpected(stage string, selected int, l *LocalCircuit, ctx [4]frontend.Variable, slots [2][10]frontend.Variable) (*big.Int, error) {
	if stage == "pair" {
		return bnOpen(bnWords(bnPairTag, ctx[:], slots[0][:], slots[1][:]))
	}
	if l == nil || selected < 0 || selected >= len(l.OutputY) {
		return nil, fmt.Errorf("invalid selected output")
	}
	var d [14]frontend.Variable
	copy(d[:4], l.PI[:4])
	copy(d[4:], l.PI[34+10*selected:44+10*selected])
	var coupon uint32
	if stage == "mint" {
		coupon = uint32(uintWitness(l.PI[6]))
	}
	return bnReceiveDigest(stage, d, coupon)
}

func newBNAssignment(stage string, selected int, l *LocalCircuit, ctx [4]frontend.Variable, slots [2][10]frontend.Variable, parentProofs []native.Proof) (*bnCircuit, error) {
	n, err := bnParents(stage)
	if err != nil {
		return nil, err
	}
	if len(parentProofs) != n {
		return nil, fmt.Errorf("expected %d parent proofs, got %d", n, len(parentProofs))
	}
	digest, err := bnExpected(stage, selected, l, ctx, slots)
	if err != nil {
		return nil, err
	}
	c := &bnCircuit{Digest: digest, stage: stage}
	if stage == "pair" {
		c.Pair = []bnPairData{{Context: ctx, Slots: slots}}
	} else {
		c.Local = []bnLocal{bnPrivate(l, selected)}
	}
	for _, p := range parentProofs {
		q, err := rec.ValueOfProof[bn.G1Affine, bn.G2Affine](p)
		if err != nil {
			return nil, err
		}
		c.Parents = append(c.Parents, q)
	}
	return c, nil
}
