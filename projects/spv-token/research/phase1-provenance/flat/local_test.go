package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
)

// This optional solver preflight uses the same public fields and raw wire as
// the prover. The transfer packet is first reduced to the current transaction.
func TestLocalWitness(t *testing.T) {
	name := os.Getenv("LOCAL_SOLVE")
	if name == "" {
		t.Skip("set LOCAL_SOLVE to a fixture name and LOCAL_CLAIMS to the claim directory")
	}
	stage := map[string]string{"mint_a": "mint", "mint_b": "mint", "merge": "merge", "next": "next", "roll": "next"}[name]
	fixture := os.Getenv("LOCAL_FIXTURE")
	if fixture == "" {
		fixture = "../versions/lab-v1/reference.json"
	}
	b, err := os.ReadFile(fixture)
	if err != nil {
		t.Fatal(err)
	}
	var full flatRawPacket
	if err = json.Unmarshal(b, &full); err != nil {
		t.Fatal(err)
	}
	only := map[string]string{name: full.Transactions[name]}
	if stage == "mint" {
		only["anchor"] = full.Transactions["anchor"]
	}
	limited, err := json.Marshal(flatRawPacket{Transactions: only})
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(t.TempDir(), "received.json")
	if err = os.WriteFile(path, limited, 0600); err != nil {
		t.Fatal(err)
	}
	claim, err := readLocalClaim(filepath.Join(os.Getenv("LOCAL_CLAIMS"), name+".claim.json"))
	if err != nil {
		t.Fatal(err)
	}
	c, err := localShape(stage)
	if err != nil {
		t.Fatal(err)
	}
	field := ecc.BLS12_377.ScalarField()
	cs, err := frontend.Compile(field, r1cs.NewBuilder, c)
	if err != nil {
		t.Fatal(err)
	}
	a, err := loadLocal(path, name, claim)
	if err != nil {
		t.Fatal(err)
	}
	w, err := frontend.NewWitness(a, field)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = cs.Solve(w); err != nil {
		t.Fatal(err)
	}
	// A different output amount is an inert receipt claim; raw tx bytes stay identical.
	a.PI[34+4] = uintWitness(a.PI[34+4]) + 1
	w, err = frontend.NewWitness(a, field)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = cs.Solve(w); err == nil {
		t.Fatal("wrong output amount accepted")
	}
	t.Logf("%s full local constraint solve passed (%d rows)", name, cs.GetNbConstraints())
}
