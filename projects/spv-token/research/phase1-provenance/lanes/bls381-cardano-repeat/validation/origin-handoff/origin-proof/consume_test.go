package main

import (
	"crypto/sha256"
	"encoding/json"
	"math/big"
	"math/bits"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	native "github.com/consensys/gnark/backend/groth16"
	g381 "github.com/consensys/gnark/backend/groth16/bls12-381"
	"github.com/consensys/gnark/constraint/solver"
	"github.com/consensys/gnark/frontend"
	fcs "github.com/consensys/gnark/frontend/cs"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	bls "github.com/consensys/gnark/std/algebra/emulated/sw_bls12381"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

// The Script wrapper must authenticate ParentID against the producer wire.
type originConsume struct {
	Digest   frontend.Variable `gnark:",public"`
	Parent   originOpening
	ParentID [2]frontend.Variable
	Selected frontend.Variable
	Proof    p23Proof
	Key      p23VK `gnark:"-"`
}

func (c *originConsume) Define(api frontend.API) error {
	api.AssertIsBoolean(c.Selected)
	for _, half := range c.ParentID {
		api.ToBinary(half, 128)
	}
	if err := p23Verify(api, c.Key, c.Proof, bnCommit(api, c.Parent.words())); err != nil {
		return err
	}
	var slot [10]frontend.Variable
	copy(slot[:2], c.ParentID[:])
	for i := range 8 {
		slot[2+i] = api.Select(c.Selected, c.Parent.Outputs[1][i], c.Parent.Outputs[0][i])
	}
	api.AssertIsEqual(slot[2], c.Selected)
	api.AssertIsEqual(c.Digest, bnCommit(api, bnWords(p23TokenTag, c.Parent.Context[:], slot[:])))
	return nil
}

func TestConsumeOrigin(t *testing.T) {
	out, pin := os.Getenv("ORIGIN_OUT"), os.Getenv("ORIGIN_VK_PIN")
	if pin == "" {
		t.Fatal("expected configured test-profile VK SHA-256")
	}
	check := func(err error) {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
	}
	read := func(path string) []byte {
		b, err := os.ReadFile(path)
		check(err)
		return b
	}
	vk := new(g381.VerifyingKey)
	_, err := readAuthObject(filepath.Join(out, "origin.vk"), vk, pin)
	check(err)
	check(p23CheckReceiptABI(vk))
	proof := native.NewProof(ecc.BLS12_381)
	_, err = readAuthObject(filepath.Join(out, "origin.proof"), proof, "")
	check(err)
	var a originConsume
	check(json.Unmarshal(read(filepath.Join(out, "opening.json")), &a.Parent))
	producer := read(filepath.Join(os.Getenv("ORIGIN_CARDANO"), "mixed-fixture/join.bin"))
	h := sha256.Sum256(producer)
	h = sha256.Sum256(h[:])
	readLE := func(b []byte) *big.Int {
		out := make([]byte, len(b))
		for i, v := range b {
			out[len(b)-i-1] = v
		}
		return new(big.Int).SetBytes(out)
	}
	a.ParentID = [2]frontend.Variable{readLE(h[:16]), readLE(h[16:])}
	a.Proof, err = rec.ValueOfProof[bls.G1Affine, bls.G2Affine](proof)
	check(err)
	shape := originConsume{}
	shape.Key, err = rec.ValueOfVerifyingKeyFixed[bls.G1Affine, bls.G2Affine, bls.GTEl](vk)
	check(err)
	abi, err := frontend.Compile(p23Field, r1cs.NewBuilder, &sizeParent{Secret: make([]frontend.Variable, 1), Public: make([]frontend.Variable, 1)})
	check(err)
	shape.Proof = rec.PlaceholderProof[bls.G1Affine, bls.G2Affine](abi)
	start := time.Now()
	cs, err := frontend.Compile(p23Field, r1cs.NewBuilder, &shape)
	check(err)
	report := map[string]any{"input_vk_sha256": pin, "constraints": cs.GetNbConstraints(),
		"domain_log2": bits.Len(uint(cs.GetNbConstraints() + cs.GetNbPublicVariables() - 1)),
		"compile_s":   time.Since(start).Seconds(), "new_successor_proof": false,
		"scope": "genuine Origin as recursive witness inside consumer R1CS; Script must authenticate finalized txid"}
	solve := func(candidate *originConsume, label string, expected bool) {
		w, err := frontend.NewWitness(candidate, p23Field)
		check(err)
		start := time.Now()
		err = cs.IsSolved(w, solver.OverrideHint(solver.GetHintID(fcs.Bsb22CommitmentComputePlaceholder), originDiag))
		if (err == nil) != expected {
			t.Fatalf("%s: %v", label, err)
		}
		report[label] = map[string]any{"accepted": err == nil, "seconds": time.Since(start).Seconds()}
	}
	for i, label := range []string{"selected_vout_0", "selected_vout_1"} {
		a.Selected = i
		slot := append(a.ParentID[:], a.Parent.Outputs[i][:]...)
		a.Digest, err = p23Open(bnWords(p23TokenTag, a.Parent.Context[:], slot))
		check(err)
		solve(&a, label, true)
	}
	wrong := a
	wrong.Selected = 0
	solve(&wrong, "wrong_vout_same_txid", false)
	wrong = a
	wrong.Parent.Outputs[0][2] = 19
	solve(&wrong, "old_proof_new_output", false)
	b, err := json.MarshalIndent(report, "", "  ")
	check(err)
	check(os.WriteFile(filepath.Join(out, "next-consumption.json"), append(b, '\n'), 0600))
}
