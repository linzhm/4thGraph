package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"testing"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
)

// Opt-in check of the complete compiled R1CS on the independent, mined graph.
// Proof-only acceptance has a separate entry point and requires a Groth16 proof.
func TestExactConfirmedWitness(t *testing.T) {
	stage := os.Getenv("EXACT_FLAT_STAGE")
	if stage == "" {
		t.Skip("set EXACT_FLAT_STAGE, EXACT_FLAT_PACKET and EXACT_FLAT_CLAIM")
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

	b, err := os.ReadFile(os.Getenv("EXACT_FLAT_CLAIM"))
	if err != nil {
		t.Fatal(err)
	}
	var p claim
	if err = json.Unmarshal(b, &p); err != nil {
		t.Fatal(err)
	}
	cold, err := p.public(stage)
	if err != nil {
		t.Fatal(err)
	}
	expected, err := frontend.NewWitness(cold, field, frontend.PublicOnly())
	if err != nil {
		t.Fatal(err)
	}
	assignment, err := loadFlat(os.Getenv("EXACT_FLAT_PACKET"), stage, int(*p.Vout))
	if err != nil {
		t.Fatal(err)
	}
	witness, err := frontend.NewWitness(assignment, field)
	if err != nil {
		t.Fatal(err)
	}
	pub, err := witness.Public()
	if err != nil {
		t.Fatal(err)
	}
	actualBytes, err := bytesOf(pub)
	if err != nil {
		t.Fatal(err)
	}
	expectedBytes, err := bytesOf(expected)
	if err != nil || !bytes.Equal(actualBytes, expectedBytes) {
		t.Fatal("independent payment claim mismatch")
	}
	if _, err = cs.Solve(witness); err != nil {
		t.Fatal(err)
	}
	h := sha256.New()
	n, err := cs.WriteTo(h)
	if err != nil {
		t.Fatal(err)
	}
	report := map[string]any{"stage": stage, "confirmed_target_txid": p.TxID, "vout": *p.Vout,
		"satisfied": true, "commitment_mode": "gnark test solver challenge",
		"rows": cs.GetNbConstraints(), "public_elements": cs.GetNbPublicVariables() - 1,
		"marks": shape.marks, "r1cs_sha256": fmt.Sprintf("%x", h.Sum(nil)), "r1cs_bytes": n}
	if path := os.Getenv("EXACT_FLAT_REPORT"); path != "" {
		if err = writeJSON(path, report); err != nil {
			t.Fatal(err)
		}
	}
	t.Logf("%s confirmed witness satisfies %d constraints; R1CS sha256 %x", stage, cs.GetNbConstraints(), h.Sum(nil))
}
