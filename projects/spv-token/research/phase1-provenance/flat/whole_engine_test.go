//go:build authengine

package main

import (
	"testing"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/test"
)

// Executes all six fixture transactions against the same circuit assertions.
// The gnark test engine omits R1CS synthesis, setup and proof generation.
func TestFullRollArithmetic(t *testing.T) {
	const target = "f4b6b6a59b74db58ea33956d22a73ae937cc9359531ea22f2d5fab215469100a"
	shape, err := newShape("roll")
	if err != nil {
		t.Fatal(err)
	}
	w, err := loadFlat("../versions/lab-v1/reference.json", "roll", 0)
	if err != nil {
		t.Fatal(err)
	}
	p := claimFrom(w, "roll")
	if p.TxID != target || *p.Amount != 43 || *p.Revision != 3 || *p.Vout != 0 {
		t.Fatal("witness resolves to a different roll output")
	}
	field := ecc.BLS12_381.ScalarField()
	full, err := frontend.NewWitness(w, field)
	if err != nil {
		t.Fatal(err)
	}
	pub, err := full.Public()
	if err != nil {
		t.Fatal(err)
	}
	rawFull, err := bytesOf(full)
	if err != nil {
		t.Fatal(err)
	}
	rawPub, err := bytesOf(pub)
	if err != nil {
		t.Fatal(err)
	}
	t.Logf("input witness %d bytes, public witness %d bytes", len(rawFull), len(rawPub))
	if err = test.IsSolved(shape, w, field); err != nil {
		t.Fatal(err)
	}
	w.Amount = 44
	if err = test.IsSolved(shape, w, field); err == nil {
		t.Fatal("incorrect receipt amount accepted")
	}
}
