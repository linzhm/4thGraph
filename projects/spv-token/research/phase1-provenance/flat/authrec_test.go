package main

import (
	"math/big"
	"testing"

	"github.com/consensys/gnark-crypto/ecc"
	native "github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	bls "github.com/consensys/gnark/std/algebra/native/sw_bls12377"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

// A small committed relation exercises transcript, subgroup, fixed VK, ABI and
// cross-field wiring. It has no Bitcoin authorization logic and emits no receipts.
type authABITest struct {
	Values [localWidth]frontend.Variable
	Public [localWidth]frontend.Variable `gnark:",public"`
}

func (c *authABITest) Define(api frontend.API) error {
	for i, v := range c.Values {
		api.AssertIsEqual(v, c.Public[i])
	}
	h, err := api.(frontend.Committer).Commit(c.Values[:]...)
	if err != nil {
		return err
	}
	api.AssertIsDifferent(h, 0)
	return nil
}

func TestAuthMergeProofWiring(t *testing.T) {
	if testing.Short() {
		t.Skip("compiles the complete 3-verifier merge circuit")
	}
	inner, outer := ecc.BLS12_377.ScalarField(), ecc.BW6_761.ScalarField()
	ccs, err := frontend.Compile(inner, r1cs.NewBuilder, &authABITest{})
	if err != nil {
		t.Fatal(err)
	}
	pk, vk, err := native.Setup(ccs)
	if err != nil {
		t.Fatal(err)
	}
	key, err := rec.ValueOfVerifyingKeyFixed[bls.G1Affine, bls.G2Affine, bls.GT](vk)
	if err != nil {
		t.Fatal(err)
	}
	var pis [3][localWidth]frontend.Variable
	for i := range pis {
		for j := range pis[i] {
			pis[i][j] = 0
		}
		pis[i][0] = new(big.Int).Lsh(big.NewInt(1), 125)
		pis[i][1] = 2
		pis[i][2] = 3
		pis[i][3] = 4
	}
	for i := range 2 {
		copy(pis[i][4:6], pis[i][0:2])
		pis[i][6] = i
		for j := 0; j < 10; j++ {
			pis[i][34+j] = 5 + 10*i + j
		}
		pis[i][36] = 0
		copy(pis[2][4+10*i:14+10*i], pis[i][34:44])
	}
	for j := 0; j < 20; j++ {
		pis[2][34+j] = 50 + j
	}
	pis[2][36], pis[2][46] = 0, 1

	makeProof := func(pi [localWidth]frontend.Variable) authLocal {
		w, err := frontend.NewWitness(&authABITest{Values: pi, Public: pi}, inner)
		if err != nil {
			t.Fatal(err)
		}
		p, err := native.Prove(ccs, pk, w, rec.GetNativeProverOptions(outer, inner))
		if err != nil {
			t.Fatal(err)
		}
		q, err := rec.ValueOfProof[bls.G1Affine, bls.G2Affine](p)
		if err != nil {
			t.Fatal(err)
		}
		return authLocal{Proof: q, PI: pi}
	}
	example := &authMerge{MintKey: key, MergeKey: key, MintA: makeProof(pis[0]), MintB: makeProof(pis[1]), Merge: makeProof(pis[2])}
	copy(example.Claim.PI[:4], pis[2][:4])
	copy(example.Claim.PI[4:], pis[2][44:54])
	w, err := frontend.NewWitness(example, outer)
	if err != nil {
		t.Fatal(err)
	}
	// Construct an actual valid second parent proof for the wrong coupon. Its
	// in-circuit Groth16 check passes; the distinct coupon linkage must reject.
	bad := *example
	pis[1][6] = 0
	bad.MintB = makeProof(pis[1])
	wBad, err := frontend.NewWitness(&bad, outer)
	if err != nil {
		t.Fatal(err)
	}
	compiled, err := frontend.Compile(outer, r1cs.NewBuilder, example)
	if err != nil {
		t.Fatal(err)
	}
	t.Logf("synthetic ABI, 3 real proofs with checked statements: %d R1CS, %d outer commitments", compiled.GetNbConstraints(), len(compiled.GetCommitments().CommitmentIndexes()))
	if err = compiled.IsSolved(w); err != nil {
		t.Fatal(err)
	}
	if err = compiled.IsSolved(wBad); err == nil {
		t.Fatal("same coupon in both proved parents accepted")
	}
}
