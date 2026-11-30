// A repeatable one-token-input transfer circuit following the bounded BN merge.
// Its own VK is chosen after setup and enters the authenticated public digest.
package main

import (
	"fmt"
	"math/big"

	native "github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/constraint"
	"github.com/consensys/gnark/frontend"
	bn "github.com/consensys/gnark/std/algebra/emulated/sw_bn254"
	"github.com/consensys/gnark/std/math/emulated"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

const bnRepeatTag = "4GL1/regtest/BN/repeat/v1"
const bnVKTag = "4GL1/regtest/BN/vk/v1"

// The VK encoding hashes exactly the verifier data used by AssertProof. The
// native conversion computes E=pair(Alpha,Beta), negates Gamma and Delta, and
// maps the Fp12 element into gnark's BN basis. Fp components use four LE64
// limbs. The header fixes K, Pedersen keys and public commitment index arities.
func bnKeyCoords(k *bnVK) ([]*emulated.Element[bn.BaseField], error) {
	if len(k.G1.K) != 3 || len(k.CommitmentKeys) != 1 || len(k.PublicAndCommitmentCommitted) != 1 || len(k.PublicAndCommitmentCommitted[0]) != 0 {
		return nil, fmt.Errorf("repeat requires one public Fr, three IC points and one private-only commitment")
	}
	e := &k.E
	all := []*emulated.Element[bn.BaseField]{&e.A0, &e.A1, &e.A2, &e.A3, &e.A4, &e.A5, &e.A6, &e.A7, &e.A8, &e.A9, &e.A10, &e.A11}
	for i := range k.G1.K {
		p := &k.G1.K[i]
		all = append(all, &p.X, &p.Y)
	}
	c := &k.CommitmentKeys[0]
	for _, p := range []*bn.G2Affine{&k.G2.GammaNeg, &k.G2.DeltaNeg, &c.G, &c.GSigmaNeg} {
		if p.Lines != nil {
			return nil, fmt.Errorf("dynamic VK must compute pairing lines from its coordinates")
		}
		all = append(all, &p.P.X.A0, &p.P.X.A1, &p.P.Y.A0, &p.P.Y.A1)
	}
	return all, nil
}
func bnVKHeader() []frontend.Variable {
	// IC count, commitment-key count, commitment index list count, length of
	// its sole public-index sublist, Fp coefficient count, and limb bit width.
	return []frontend.Variable{new(big.Int).SetBytes([]byte(bnVKTag)), 3, 1, 1, 0, 34, 64}
}
func bnVKNative(key native.VerifyingKey) (*big.Int, error) {
	if key == nil || key.CurveID().ScalarField().Cmp(bnField) != 0 {
		return nil, fmt.Errorf("expected BN254 VK")
	}
	dynamic, err := rec.ValueOfVerifyingKey[bn.G1Affine, bn.G2Affine, bn.GTEl](key)
	if err != nil {
		return nil, err
	}
	coordinates, err := bnKeyCoords(&dynamic)
	if err != nil {
		return nil, err
	}
	words := bnVKHeader()
	for _, x := range coordinates {
		x.Initialize(bnField)
		if len(x.Limbs) != 4 {
			return nil, fmt.Errorf("expected four native Fp limbs")
		}
		words = append(words, x.Limbs...)
	}
	return bnOpen(words)
}
func bnKeyCommit(api frontend.API, k *bnVK) (frontend.Variable, error) {
	coords, err := bnKeyCoords(k)
	if err != nil {
		return nil, err
	}
	field, err := emulated.NewField[bn.BaseField](api)
	if err != nil {
		return nil, err
	}
	words := bnVKHeader()
	for _, x := range coords {
		if len(x.Limbs) != 4 {
			return nil, fmt.Errorf("expected four constrained Fp limbs")
		}
		field.AssertIsInRange(x)
		words = append(words, x.Limbs...)
	}
	// Proof points are checked by bnVerify. VK coordinates are bound to a
	// receiver-approved hash; we also enforce membership of all G1/G2 points.
	pr, err := bn.NewPairing(api)
	if err != nil {
		return nil, err
	}
	for i := range k.G1.K {
		pr.AssertIsOnG1(&k.G1.K[i])
	}
	c := &k.CommitmentKeys[0]
	for _, p := range []*bn.G2Affine{&k.G2.GammaNeg, &k.G2.DeltaNeg, &c.G, &c.GSigmaNeg} {
		pr.AssertIsOnG2(p)
	}
	return bnCommit(api, words), nil
}
func bnRepeatWords(self frontend.Variable, ctx, slot []frontend.Variable) []frontend.Variable {
	return bnWords(bnRepeatTag, []frontend.Variable{self}, ctx, slot)
}

type bnRepeat struct {
	Digest      frontend.Variable `gnark:",public"`
	Local       bnLocal
	ParentKey   bnVK
	ParentProof bnProof
	SelfHash    frontend.Variable
	Recurrent   frontend.Variable
	mergeHash   *big.Int
}

func (c *bnRepeat) Define(api frontend.API) error {
	// The local relation enforces a strictly increasing u32 revision, which
	// supplies a decreasing induction measure when following parent proofs.
	if err := c.Local.asLocal(4).Define(api); err != nil {
		return err
	}
	ctx := c.Local.Fields[:4]
	prev := c.Local.Fields[4:14]
	actual, err := bnKeyCommit(api, &c.ParentKey)
	if err != nil {
		return err
	}
	api.AssertIsBoolean(c.Recurrent)
	api.AssertIsEqual(actual, api.Select(c.Recurrent, c.SelfHash, c.mergeHash))
	base := bnCommit(api, bnWords(bnTokenTag, ctx, prev))
	repeated := bnCommit(api, bnRepeatWords(c.SelfHash, ctx, prev))
	if err := bnVerify(api, c.ParentKey, c.ParentProof, api.Select(c.Recurrent, repeated, base)); err != nil {
		return err
	}
	api.AssertIsBoolean(c.Local.Selected)
	out := selectBytes(api, c.Local.Selected, c.Local.Fields[34:44], c.Local.Fields[44:54])
	api.AssertIsEqual(c.Digest, bnCommit(api, bnRepeatWords(c.SelfHash, ctx, out)))
	return nil
}

func newBNRepeatShape(parentCS constraint.ConstraintSystem, mergeVK native.VerifyingKey) (*bnRepeat, error) {
	base, err := bnVKNative(mergeVK)
	if err != nil {
		return nil, err
	}
	l, err := localShape("next")
	if err != nil {
		return nil, err
	}
	parent := rec.PlaceholderVerifyingKey[bn.G1Affine, bn.G2Affine, bn.GTEl](parentCS)
	if _, err = bnKeyCoords(&parent); err != nil {
		return nil, err
	}
	return &bnRepeat{Local: bnPrivate(l, nil), ParentKey: parent, ParentProof: rec.PlaceholderProof[bn.G1Affine, bn.G2Affine](parentCS), mergeHash: base}, nil
}
func bnRepeatReceiveDigest(d [14]frontend.Variable, selfVK native.VerifyingKey) (*big.Int, error) {
	// The staged receiver codec applies the bounds of the same 14-field opening.
	if _, err := bnReceiveDigest("next", d, 0); err != nil {
		return nil, err
	}
	real, err := bnVKNative(selfVK)
	if err != nil {
		return nil, err
	}
	return bnOpen(bnRepeatWords(real, d[:4], d[4:]))
}
func newBNRepeatAssignment(l *LocalCircuit, selected int, recurrent bool, selfVK, parentVK native.VerifyingKey, parentProof native.Proof) (*bnRepeat, error) {
	if l == nil || selected < 0 || selected > 1 {
		return nil, fmt.Errorf("invalid current transaction or output")
	}
	var d [14]frontend.Variable
	copy(d[:4], l.PI[:4])
	copy(d[4:], l.PI[34+10*selected:44+10*selected])
	digest, err := bnRepeatReceiveDigest(d, selfVK)
	if err != nil {
		return nil, err
	}
	self, err := bnVKNative(selfVK)
	if err != nil {
		return nil, err
	}
	key, err := rec.ValueOfVerifyingKey[bn.G1Affine, bn.G2Affine, bn.GTEl](parentVK)
	if err != nil {
		return nil, err
	}
	if _, err := bnKeyCoords(&key); err != nil {
		return nil, err
	}
	proof, err := rec.ValueOfProof[bn.G1Affine, bn.G2Affine](parentProof)
	if err != nil {
		return nil, err
	}
	var flag int
	if recurrent {
		flag = 1
	}
	return &bnRepeat{Digest: digest, Local: bnPrivate(l, selected), ParentKey: key, ParentProof: proof, SelfHash: self, Recurrent: flag}, nil
}
