package main

import (
	"crypto/sha256"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"testing"

	"github.com/consensys/gnark-crypto/ecc"
	blscs "github.com/consensys/gnark/constraint/bls12-381"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	"github.com/consensys/gnark/std/math/uints"
)

func TestMinedIssuanceOpening(t *testing.T) {
	root := os.Getenv("DEMO70_ISSUANCE_FIXTURE")
	if root == "" {
		t.Skip("prepare the mined issuance fixture and set DEMO70_ISSUANCE_FIXTURE")
	}
	policy := filepath.Join(root, "policy.json")
	raw, err := os.ReadFile(policy)
	if err != nil {
		t.Fatal(err)
	}
	layout, err := loadIssuance(policy, fmt.Sprintf("%x", sha256.Sum256(raw)))
	if err != nil {
		t.Fatal(err)
	}
	a, _, err := layout.expectation(filepath.Join(root, "expect.json"))
	if err != nil {
		t.Fatal(err)
	}
	secret, err := readJSON[map[string]string](filepath.Join(root, "witness.json"))
	if err != nil {
		t.Fatal(err)
	}
	right, err := decodeHex(secret["right_unlocking"], layout.rightUnlockingLen)
	if err != nil {
		t.Fatal(err)
	}
	mint, err := decodeHex(secret["mint_unlocking"], layout.mintUnlockingLen)
	if err != nil {
		t.Fatal(err)
	}
	field := ecc.BLS12_381.ScalarField()
	shape := &issuanceCircuit{Layout: layout, RightUnlocking: make([]uints.U8, len(right)), MintUnlocking: make([]uints.U8, len(mint))}
	cs, err := frontend.Compile(field, r1cs.NewBuilder, shape)
	if err != nil {
		t.Fatal(err)
	}
	changedRight, changedMint := append([]byte(nil), right...), append([]byte(nil), mint...)
	changedRight[0] ^= 1
	changedMint[0] ^= 1
	for _, check := range []struct {
		name        string
		right, mint []byte
		valid       bool
	}{
		{"mined issuance", right, mint, true},
		{"changed issuance-right bytes", changedRight, mint, false},
		{"changed mint bytes", right, changedMint, false},
	} {
		t.Run(check.name, func(t *testing.T) {
			a.RightUnlocking, a.MintUnlocking = uints.NewU8Array(check.right), uints.NewU8Array(check.mint)
			w, err := frontend.NewWitness(&a, field)
			if err != nil {
				t.Fatal(err)
			}
			err = cs.IsSolved(w)
			if check.valid && err != nil {
				t.Fatal(err)
			}
			var constraintFailed *blscs.UnsatisfiedConstraintError
			if !check.valid && !errors.As(err, &constraintFailed) {
				t.Fatalf("expected an unsatisfied issuance constraint, got %v", err)
			}
		})
	}
}
