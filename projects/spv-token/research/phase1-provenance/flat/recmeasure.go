package main

import (
	"fmt"
	"github.com/consensys/gnark-crypto/ecc"
	native "github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	"github.com/consensys/gnark/std/algebra"
	"github.com/consensys/gnark/std/math/emulated"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

// The inner relation reproduces public-input and private-commitment arity. All
// IC bases correspond to constrained public values. No ledger logic is counted.
type sizeParent struct {
	NoCommit bool `gnark:"-"`
	Secret   []frontend.Variable
	Public   []frontend.Variable `gnark:",public"`
}

func (c *sizeParent) Define(api frontend.API) error {
	for i, v := range c.Secret {
		api.AssertIsEqual(api.Mul(v, v), c.Public[i])
	}
	if c.NoCommit {
		return nil
	}
	x, err := api.(frontend.Committer).Commit(c.Secret...)
	if err != nil {
		return err
	}
	api.AssertIsDifferent(x, 0)
	return nil
}

type sizeOuter[F emulated.FieldParams, P algebra.G1ElementT, Q algebra.G2ElementT, T algebra.GtElementT] struct {
	Proofs     []rec.Proof[P, Q]
	Statements []rec.Witness[F]
	Key        rec.VerifyingKey[P, Q, T] `gnark:"-"`
}

func (c *sizeOuter[F, P, Q, T]) Define(api frontend.API) error {
	v, err := rec.NewVerifier[F, P, Q, T](api)
	if err != nil {
		return err
	}
	for i, p := range c.Proofs {
		if err := v.AssertProof(c.Key, p, c.Statements[i], rec.WithSubgroupCheck()); err != nil {
			return err
		}
	}
	return nil
}

// Compile the verifier with a genuine, constant key with precomputed pairing
// lines. The small inner proofs use the recursion-compatible hash to field.
// Outer statements are private witnesses; a ledger circuit must additionally
// link each one to the actual parent and the new public output.
func sizeRecursiveVerifier[F emulated.FieldParams, P algebra.G1ElementT, Q algebra.G2ElementT, T algebra.GtElementT](inner, outer ecc.ID, parents, inputs int, commitment bool) (int, error) {
	shape := &sizeParent{NoCommit: !commitment, Secret: make([]frontend.Variable, inputs), Public: make([]frontend.Variable, inputs)}
	ccs, err := frontend.Compile(inner.ScalarField(), r1cs.NewBuilder, shape)
	if err != nil {
		return 0, err
	}
	expected := 0
	if commitment {
		expected = 1
	}
	if len(ccs.GetCommitments().CommitmentIndexes()) != expected {
		return 0, fmt.Errorf("unexpected commitment count")
	}
	pk, vk, err := native.Setup(ccs)
	if err != nil {
		return 0, err
	}
	fixed, err := rec.ValueOfVerifyingKeyFixed[P, Q, T](vk)
	if err != nil {
		return 0, err
	}
	dst := sizeOuter[F, P, Q, T]{Key: fixed}
	for i := 0; i < parents; i++ {
		w := &sizeParent{NoCommit: !commitment, Secret: make([]frontend.Variable, inputs), Public: make([]frontend.Variable, inputs)}
		for j := 0; j < inputs; j++ {
			x := 2 + i*inputs + j
			w.Secret[j], w.Public[j] = x, x*x
		}
		witness, err := frontend.NewWitness(w, inner.ScalarField())
		if err != nil {
			return 0, err
		}
		proof, err := native.Prove(ccs, pk, witness, rec.GetNativeProverOptions(outer.ScalarField(), inner.ScalarField()))
		if err != nil {
			return 0, err
		}
		pub, err := witness.Public()
		if err != nil {
			return 0, err
		}
		if err = native.Verify(proof, vk, pub, rec.GetNativeVerifierOptions(outer.ScalarField(), inner.ScalarField())); err != nil {
			return 0, err
		}
		dst.Proofs = append(dst.Proofs, rec.PlaceholderProof[P, Q](ccs))
		dst.Statements = append(dst.Statements, rec.PlaceholderWitness[F](ccs))
	}
	compiled, err := frontend.Compile(outer.ScalarField(), r1cs.NewBuilder, &dst)
	if err != nil {
		return 0, err
	}
	return compiled.GetNbConstraints(), nil
}
