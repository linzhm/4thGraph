package main

import (
	"os"
	"testing"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
)

// Opt-in witness preflight for the complete bounded relation. In tests gnark
// samples solver challenges; the prove CLI validates the real commitment proof.
func TestFullWitness(t *testing.T) {
	stage := os.Getenv("FLAT_SOLVE")
	if stage == "" {
		t.Skip("set FLAT_SOLVE=merge, next or roll for the multi-million-row solve")
	}
	shape, err := newShape(stage)
	if err != nil {
		t.Fatal(err)
	}
	field := ecc.BLS12_381.ScalarField()
	cs, err := frontend.Compile(field, r1cs.NewBuilder, shape)
	if err != nil {
		t.Fatal(err)
	}
	vout := 1
	if stage == "roll" {
		vout = 0
	}
	assignment, err := loadFlat("../versions/lab-v1/reference.json", stage, vout)
	if err != nil {
		t.Fatal(err)
	}
	full, err := frontend.NewWitness(assignment, field)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = cs.Solve(full); err != nil {
		t.Fatal(err)
	}
	// Alter only the receipt claim. The signed history stays untouched.
	assignment.Amount = uintWitness(assignment.Amount) + 1
	wrong, err := frontend.NewWitness(assignment, field)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = cs.Solve(wrong); err == nil {
		t.Fatal("incorrect target quantity satisfied full relation")
	}
}
