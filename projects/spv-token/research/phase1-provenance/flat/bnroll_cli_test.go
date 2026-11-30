package main

import (
	"encoding/json"
	"math/big"
	"os"
	"path/filepath"
	"testing"

	native "github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

// This small component isolates the public claim / transcript / key-pinning
// boundary of the command. The archived full-DAG proving run tests the ledger.
type coldEnvelopeProbe struct {
	X, Y frontend.Variable
	PI   frontend.Variable `gnark:",public"`
}

func (c *coldEnvelopeProbe) Define(api frontend.API) error {
	api.AssertIsEqual(api.Mul(c.X, c.Y), c.PI)
	k, e := api.(frontend.Committer).Commit(c.X)
	if e != nil {
		return e
	}
	api.AssertIsDifferent(k, 0)
	return nil
}
func TestBNColdRollEnvelope(t *testing.T) {
	c, e := frontend.Compile(bnField, r1cs.NewBuilder, &coldEnvelopeProbe{})
	if e != nil {
		t.Fatal(e)
	}
	pk, vk, e := native.Setup(c)
	if e != nil {
		t.Fatal(e)
	}
	dir := t.TempDir()
	b, e := os.ReadFile("../versions/lab-v1/payment-requests.json")
	if e != nil {
		t.Fatal(e)
	}
	var req map[string]json.RawMessage
	if e = json.Unmarshal(b, &req); e != nil {
		t.Fatal(e)
	}
	reqFile := filepath.Join(dir, "expected.json")
	if e = os.WriteFile(reqFile, req["roll-0"], 0600); e != nil {
		t.Fatal(e)
	}
	opening, e := authClaim(reqFile, "roll")
	if e != nil {
		t.Fatal(e)
	}
	digest, e := bnRepeatReceiveDigest(opening.PI, vk)
	if e != nil {
		t.Fatal(e)
	}
	w, e := frontend.NewWitness(&coldEnvelopeProbe{X: digest, Y: big.NewInt(1), PI: digest}, bnField)
	if e != nil {
		t.Fatal(e)
	}
	p, e := native.Prove(c, pk, w, rec.GetNativeProverOptions(bnField, bnField))
	if e != nil {
		t.Fatal(e)
	}
	vkRaw, e := bytesOf(vk)
	if e != nil {
		t.Fatal(e)
	}
	a := args{Mode: "bn-repeat-verify", Stage: "roll", Claim: reqFile, Pin: checksum(vkRaw), VK: filepath.Join(dir, "fixed.vk"), Proof: filepath.Join(dir, "receipt.proof")}
	if e = os.WriteFile(a.VK, vkRaw, 0600); e != nil {
		t.Fatal(e)
	}
	if _, e = saveBNObject(a.Proof, p); e != nil {
		t.Fatal(e)
	}
	if e = bnCommand(a); e != nil {
		t.Fatal(e)
	}
	if e = os.WriteFile(reqFile, req["roll-1"], 0600); e != nil {
		t.Fatal(e)
	}
	if e = bnCommand(a); e == nil {
		t.Fatal("receipt accepted a different output")
	}
}
