package main

import (
	"encoding/json"
	"os"
	"testing"

	"github.com/consensys/gnark-crypto/ecc"
	native "github.com/consensys/gnark/backend/groth16"
	bwkey "github.com/consensys/gnark/backend/groth16/bw6-761"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	bw "github.com/consensys/gnark/std/algebra/emulated/sw_bw6761"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

type noCommitSample struct {
	Public  [14]frontend.Variable `gnark:",public"`
	Private [14]frontend.Variable
}

func (c *noCommitSample) Define(api frontend.API) error {
	for i := range c.Public {
		api.AssertIsEqual(api.Mul(c.Private[i], c.Private[i]), c.Public[i])
	}
	return nil
}

type checkPlainPair struct {
	PI    [14]frontend.Variable
	Proof authBWProof
	Key   authBWVK          `gnark:"-"`
	Const authPairConstants `gnark:"-"`
}

func (c *checkPlainPair) Define(api frontend.API) error {
	return authPlainPair(api, c.Key, c.Proof, c.PI[:], c.Const)
}

func approvedNextExample(t *testing.T) *authNext {
	t.Helper()
	*authLocalDir, *authParentDir = os.Getenv("AUTH_LOCAL"), os.Getenv("AUTH_PARENT")
	path, claim := os.Getenv("AUTH_PINS"), os.Getenv("AUTH_CLAIM")
	if *authLocalDir == "" || *authParentDir == "" || path == "" || claim == "" {
		t.Skip("set AUTH_LOCAL, AUTH_PARENT, AUTH_PINS and AUTH_CLAIM")
	}
	input, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var pins map[string]string
	if err := json.Unmarshal(input, &pins); err != nil {
		t.Fatal(err)
	}
	shape, err := authShape(args{Stage: "next", Claim: claim}, pins)
	if err != nil {
		t.Fatal(err)
	}
	return shape.(*authNext)
}

// Isolate the genuine BW6 history verifier with the key fixed to the actual
// signed merge. Go's compiler and the complete scalar/point/subgroup checks are
// identical to that component of authNext.
func TestApprovedBW6ParentRows(t *testing.T) {
	if os.Getenv("MEASURE_AUTH_PAIR") != "1" {
		t.Skip("large R1CS measurement; set MEASURE_AUTH_PAIR=1")
	}
	c := approvedNextExample(t)
	p := &checkPlainPair{PI: c.ParentPI, Key: c.ParentKey, Proof: c.ParentProof, Const: c.PairConstants}
	cs, err := frontend.Compile(ecc.BW6_761.ScalarField(), r1cs.NewBuilder, p)
	if err != nil {
		t.Fatal(err)
	}
	t.Logf("actual BW6 history verifier: %d R1CS", cs.GetNbConstraints())
}

func TestBW6PlainPair(t *testing.T) {
	if os.Getenv("MEASURE_AUTH_PAIR") != "1" {
		t.Skip("large R1CS measurement; set MEASURE_AUTH_PAIR=1")
	}
	q := ecc.BW6_761.ScalarField()
	s, err := frontend.Compile(q, r1cs.NewBuilder, &noCommitSample{})
	if err != nil {
		t.Fatal(err)
	}
	pk, vk, err := native.Setup(s)
	if err != nil {
		t.Fatal(err)
	}
	ex := &noCommitSample{}
	for i := range ex.Public {
		ex.Private[i] = 5 + i
		ex.Public[i] = (5 + i) * (5 + i)
	}
	w, err := frontend.NewWitness(ex, q)
	if err != nil {
		t.Fatal(err)
	}
	p, err := native.Prove(s, pk, w, rec.GetNativeProverOptions(q, q))
	if err != nil {
		t.Fatal(err)
	}
	pub, err := w.Public()
	if err != nil {
		t.Fatal(err)
	}
	if err = native.Verify(p, vk, pub, rec.GetNativeVerifierOptions(q, q)); err != nil {
		t.Fatal(err)
	}
	test := &checkPlainPair{PI: ex.Public, Const: authPairKey(vk.(*bwkey.VerifyingKey))}
	test.Key, err = rec.ValueOfVerifyingKeyFixed[bw.G1Affine, bw.G2Affine, bw.GTEl](vk)
	if err != nil {
		t.Fatal(err)
	}
	test.Proof, err = rec.ValueOfProof[bw.G1Affine, bw.G2Affine](p)
	if err != nil {
		t.Fatal(err)
	}
	full, err := frontend.NewWitness(test, q)
	if err != nil {
		t.Fatal(err)
	}
	cs, err := frontend.Compile(q, r1cs.NewBuilder, test)
	if err != nil {
		t.Fatal(err)
	}
	n := cs.GetNbConstraints()
	t.Logf("BW6-in-BW6, 14 bounded PI, plain key, subgroup checks and 4-pair check: %d rows; %d outer commitments", n, len(cs.GetCommitments().CommitmentIndexes()))
	if n < 1<<22 {
		if err = cs.IsSolved(full); err != nil {
			t.Fatal(err)
		}
	}
}
