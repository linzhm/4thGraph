package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"syscall"
	"testing"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	native "github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/frontend"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

// A native BLS381 terminal receipt under the separately approved program key.
// This path uses the independently expected output opening. No current/parent
// raw transactions, detached public-witness file, or past proofs are read.
func TestP23Receive(t *testing.T) {
	claim := os.Getenv("P23_PAYMENT_REQUEST")
	if claim == "" {
		t.Skip("use run.py verify")
	}
	stage := os.Getenv("P23_PAYMENT_STAGE")
	if stage != "merge" && stage != "next" {
		t.Fatal("expected merge or next request")
	}
	start := time.Now()
	var expected struct {
		TxID   string `json:"txid"`
		Vout   uint32 `json:"vout"`
		Amount uint64 `json:"amount"`
	}
	req, err := os.ReadFile(claim)
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(req, &expected); err != nil {
		t.Fatal(err)
	}
	if presented := os.Getenv("P23_PRESENTED_OPENING"); presented != "" {
		// The replay harness serializes both envelopes canonically (sorted
		// keys, compact JSON). The expected file comes from the recipient.
		if !bytes.Equal(req, []byte(presented)) {
			fmt.Println("P23_REJECT sender-opening")
			t.Fatal("received opening differs from independent request")
		}
	}
	pi, err := authClaim(claim, stage)
	if err != nil {
		t.Fatal(err)
	}
	digest, err := p23Open(bnWords(p23TokenTag, pi.PI[:4], pi.PI[4:]))
	if err != nil {
		t.Fatal(err)
	}
	pin := os.Getenv("P23_MERGE_PIN")
	if len(pin) != 64 {
		t.Fatal("independently selected VK pin required")
	}
	vk, _, err := readP23VK(os.Getenv("P23_MERGE_VK"), pin)
	if err != nil {
		t.Fatal(err)
	}
	if err = p23CheckReceiptABI(vk); err != nil {
		t.Fatal(err)
	}
	proof := native.NewProof(ecc.BLS12_381)
	if _, err = readAuthObject(os.Getenv("P23_MERGE_PROOF"), proof, ""); err != nil {
		t.Fatal(err)
	}
	pub, err := frontend.NewWitness(&p23Join{Digest: digest}, p23Field, frontend.PublicOnly())
	if err != nil {
		t.Fatal(err)
	}
	var cpuBefore, cpuAfter syscall.Rusage
	if e := syscall.Getrusage(syscall.RUSAGE_SELF, &cpuBefore); e != nil {
		t.Fatal(e)
	}
	pairingStart := time.Now()
	if err = native.Verify(proof, vk, pub, rec.GetNativeVerifierOptions(p23Field, p23Field)); err != nil {
		fmt.Println("P23_REJECT parent-relation")
		t.Fatal(err)
	}
	pairWall := time.Since(pairingStart).Seconds()
	if e := syscall.Getrusage(syscall.RUSAGE_SELF, &cpuAfter); e != nil {
		t.Fatal(e)
	}
	cpuS := float64(cpuAfter.Utime.Nano()-cpuBefore.Utime.Nano()+cpuAfter.Stime.Nano()-cpuBefore.Stime.Nano()) / 1e9
	r := map[string]any{"stage": stage, "target": []any{expected.TxID, expected.Vout}, "amount": expected.Amount, "verification_calls_per_payment": 1, "native_verify_s": pairWall, "native_verify_cpu_s": cpuS, "host_verify_s": time.Since(start).Seconds(), "ancestor_tx_or_proof_bytes": 0, "chain_inclusion": "unknown", "current_unspent": "unknown"}
	payload, err := json.Marshal(r)
	if err != nil {
		t.Fatal(err)
	}
	fmt.Printf("P23_RECEIPT %s\n", payload)
}

// Computes the public input from a recipient-supplied payment alone, e.g. to
// provision a prover's separately checked expected-public value.
func TestP23RequestedDigest(t *testing.T) {
	req := os.Getenv("P23_PAYMENT_REQUEST")
	if req == "" {
		t.Skip("use run.py digest")
	}
	stage := os.Getenv("P23_PAYMENT_STAGE")
	if stage != "merge" && stage != "next" {
		t.Fatal("expected merge or next")
	}
	pi, err := authClaim(req, stage)
	if err != nil {
		t.Fatal(err)
	}
	digest, err := p23Open(bnWords(p23TokenTag, pi.PI[:4], pi.PI[4:]))
	if err != nil {
		t.Fatal(err)
	}
	fmt.Println("P23_DIGEST", digest.String())
}
