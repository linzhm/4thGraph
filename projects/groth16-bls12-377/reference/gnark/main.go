// Generate disposable native-reference Groth16 fixtures. Only proofs and VKs leave this process.
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"math/big"
	"os"
	"runtime"

	"github.com/consensys/gnark-crypto/ecc"
	curve "github.com/consensys/gnark-crypto/ecc/bls12-377"
	"github.com/consensys/gnark-crypto/ecc/bls12-377/hash_to_curve"
	curve381 "github.com/consensys/gnark-crypto/ecc/bls12-381"
	"github.com/consensys/gnark/backend/groth16"
	native "github.com/consensys/gnark/backend/groth16/bls12-377"
	native381 "github.com/consensys/gnark/backend/groth16/bls12-381"
	"github.com/consensys/gnark/constraint"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
)

const profile = "groth16-bls12-377-fixed-statement-chronicle-v1"

type squares struct {
	Roots  []frontend.Variable
	Values []frontend.Variable `gnark:",public"`
}

func newSquares(arity int) *squares {
	return &squares{make([]frontend.Variable, arity), make([]frontend.Variable, arity)}
}

func (s *squares) Define(api frontend.API) error {
	for i := range s.Roots {
		api.AssertIsEqual(api.Mul(s.Roots[i], s.Roots[i]), s.Values[i])
	}
	return nil
}

func assignment(arity, firstRoot int) *squares {
	s := newSquares(arity)
	for i := range s.Roots {
		root := firstRoot + i
		s.Roots[i], s.Values[i] = root, root*root
	}
	return s
}

func edgeAssignment(original *squares, scalarField *big.Int) *squares {
	s := newSquares(len(original.Values))
	copy(s.Roots, original.Roots)
	copy(s.Values, original.Values)
	max := new(big.Int).Sub(scalarField, big.NewInt(1))
	root := new(big.Int).ModSqrt(max, scalarField)
	if root == nil {
		panic("the scalar field has no square root of -1")
	}
	s.Roots[0], s.Values[0] = 0, 0
	s.Roots[1], s.Values[1] = root, max
	return s
}

func publicValues(s *squares) []string {
	values := make([]string, len(s.Values))
	for i, value := range s.Values {
		values[i] = fmt.Sprint(value)
	}
	return values
}

func require(err error) {
	if err != nil {
		panic(err)
	}
}

func g1(p curve.G1Affine) []string {
	if p.IsInfinity() {
		return nil
	}
	return []string{p.X.String(), p.Y.String()}
}

func g2(p curve.G2Affine) [][]string {
	return [][]string{{p.X.A0.String(), p.X.A1.String()}, {p.Y.A0.String(), p.Y.A1.String()}}
}

func key(vk *native.VerifyingKey) map[string]any {
	if len(vk.CommitmentKeys) != 0 || len(vk.PublicAndCommitmentCommitted) != 0 {
		panic("fixture key has commitments")
	}
	ic := make([][]string, len(vk.G1.K))
	for i, p := range vk.G1.K {
		ic[i] = g1(p)
	}
	return map[string]any{"profile": profile, "alpha": g1(vk.G1.Alpha), "beta": g2(vk.G2.Beta),
		"gamma": g2(vk.G2.Gamma), "delta": g2(vk.G2.Delta), "ic": ic}
}

func prove(circuit constraint.ConstraintSystem, curveID ecc.ID, pk groth16.ProvingKey, vk groth16.VerifyingKey, s *squares) groth16.Proof {
	witness, err := frontend.NewWitness(s, curveID.ScalarField())
	require(err)
	proof, err := groth16.Prove(circuit, pk, witness)
	require(err)
	public, err := witness.Public()
	require(err)
	require(groth16.Verify(proof, vk, public))
	other := newSquares(len(s.Values))
	copy(other.Values, s.Values)
	reject := func(label string) {
		bad, err := frontend.NewWitness(other, curveID.ScalarField(), frontend.PublicOnly())
		require(err)
		if groth16.Verify(proof, vk, bad) == nil {
			panic("native verifier accepted " + label)
		}
	}
	for i, value := range s.Values {
		changed, ok := new(big.Int).SetString(fmt.Sprint(value), 10)
		if !ok {
			panic("expected an integer fixture value")
		}
		other.Values[i] = changed.Add(changed, big.NewInt(1)).Mod(changed, curveID.ScalarField())
		reject(fmt.Sprintf("a changed public input at index %d", i))
		other.Values[i] = value
	}
	if len(other.Values) > 1 {
		other.Values[0], other.Values[1] = other.Values[1], other.Values[0]
		reject("reordered public inputs")
	}
	return proof
}

func case377(proof groth16.Proof, s *squares) map[string]any {
	p := proof.(*native.Proof)
	if len(p.Commitments) != 0 {
		panic("fixture proof has commitments")
	}
	return map[string]any{
		"public": publicValues(s),
		"proof":  map[string]any{"profile": profile, "a": g1(p.Ar), "b": g2(p.Bs), "c": g1(p.Krs)},
	}
}

func fixture377(first, second *squares) map[string]any {
	circuit, err := frontend.Compile(ecc.BLS12_377.ScalarField(), r1cs.NewBuilder, newSquares(len(first.Values)))
	require(err)
	pk, vk, err := groth16.Setup(circuit)
	require(err)
	otherPK, otherVK, err := groth16.Setup(circuit)
	require(err)
	var u curve.E2
	u.A0.SetOne()
	u.A1.SetUint64(3)
	torsion := curve.MapToCurve2(&u)
	hash_to_curve.G2Isogeny(&torsion.X, &torsion.Y)
	if !torsion.IsOnCurve() || torsion.IsInSubGroup() {
		panic("G2 control must be on-curve but outside the subgroup")
	}
	var g1Torsion curve.G1Affine
	g1Torsion.Y.SetOne()
	if !g1Torsion.IsOnCurve() || g1Torsion.IsInSubGroup() {
		panic("G1 control must be on-curve but outside the subgroup")
	}
	return map[string]any{
		"vk": key(vk.(*native.VerifyingKey)), "other_vk": key(otherVK.(*native.VerifyingKey)),
		"target":              case377(prove(circuit, ecc.BLS12_377, pk, vk, first), first),
		"other_statement":     case377(prove(circuit, ecc.BLS12_377, pk, vk, second), second),
		"other_key":           case377(prove(circuit, ecc.BLS12_377, otherPK, otherVK, first), first),
		"g1_outside_subgroup": g1(g1Torsion), "g2_outside_subgroup": g2(torsion),
	}
}

func g1For381(p curve381.G1Affine) []string {
	if p.IsInfinity() {
		return []string{"0", "1", "0"}
	}
	return []string{p.X.String(), p.Y.String(), "1"}
}

func g2For381(p curve381.G2Affine) [][]string {
	return [][]string{{p.X.A0.String(), p.X.A1.String()}, {p.Y.A0.String(), p.Y.A1.String()}, {"1", "0"}}
}

func fixture381(first, second *squares) map[string]any {
	circuit, err := frontend.Compile(ecc.BLS12_381.ScalarField(), r1cs.NewBuilder, newSquares(len(first.Values)))
	require(err)
	pk, vk, err := groth16.Setup(circuit)
	require(err)
	key := vk.(*native381.VerifyingKey)
	if len(key.CommitmentKeys) != 0 || len(key.PublicAndCommitmentCommitted) != 0 {
		panic("BLS12-381 control has commitments")
	}
	makeProof := func(s *squares) map[string]any {
		proof := prove(circuit, ecc.BLS12_381, pk, vk, s).(*native381.Proof)
		if len(proof.Commitments) != 0 {
			panic("BLS12-381 proof has commitments")
		}
		return map[string]any{"protocol": "groth16", "curve": "bls12381",
			"pi_a": g1For381(proof.Ar), "pi_b": g2For381(proof.Bs), "pi_c": g1For381(proof.Krs)}
	}
	ic := make([][]string, len(key.G1.K))
	for i, p := range key.G1.K {
		ic[i] = g1For381(p)
	}
	return map[string]any{
		"vk": map[string]any{"protocol": "groth16", "curve": "bls12381", "nPublic": len(ic) - 1,
			"vk_alpha_1": g1For381(key.G1.Alpha), "vk_beta_2": g2For381(key.G2.Beta),
			"vk_gamma_2": g2For381(key.G2.Gamma), "vk_delta_2": g2For381(key.G2.Delta), "IC": ic},
		"public": publicValues(first),
		"proof":  makeProof(first),
		"other_statement": map[string]any{
			"public": publicValues(second), "proof": makeProof(second),
		},
	}
}

func main() {
	inputCount := flag.Int("public-inputs", 1, "number of independent public square outputs (1–8)")
	edges := flag.Bool("edge-public", false, "include 0 and Fr−1 in the first statement")
	flag.Parse()
	if flag.NArg() != 1 || *inputCount < 1 || *inputCount > 8 || (*edges && *inputCount < 2) {
		fmt.Fprintln(os.Stderr, "usage: go run . [--public-inputs 1..8] [--edge-public] OUTPUT")
		os.Exit(2)
	}
	first, second := assignment(*inputCount, 3), assignment(*inputCount, 3+*inputCount)
	first377, first381 := first, first
	if *edges {
		first377 = edgeAssignment(first, ecc.BLS12_377.ScalarField())
		first381 = edgeAssignment(first, ecc.BLS12_381.ScalarField())
	}
	fixture := map[string]any{
		"circuit": map[string]any{"relation": "private_roots[i]^2 = public[i]", "public_arity": *inputCount,
			"go_version": runtime.Version(), "edge_public": *edges},
		"bls12_377": fixture377(first377, second), "bls12_381_comparison": fixture381(first381, second),
	}
	out, err := os.Create(flag.Arg(0))
	require(err)
	enc := json.NewEncoder(out)
	enc.SetIndent("", "  ")
	require(enc.Encode(fixture))
	require(out.Close())
}
