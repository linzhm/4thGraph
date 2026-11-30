// Monolithic two-mint merge comparator. Uses the exact LocalCircuit relation
// and compact child statements used by pair->merge in the staged experiment.
package main

import (
	"encoding/hex"
	"math/bits"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	native "github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	bn "github.com/consensys/gnark/std/algebra/emulated/sw_bn254"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

type bnDirectJoin struct {
	Digest  frontend.Variable `gnark:",public"`
	Local   bnLocal
	Parents [2]bnProof
	Key     bnVK `gnark:"-"`
}

func (c *bnDirectJoin) Define(api frontend.API) error {
	l := &c.Local
	if err := l.asLocal(3).Define(api); err != nil {
		return err
	}
	// The local relation already enforces distinct transaction IDs and binds
	// each whole slot to the actual vin and its signed amount and scriptCode.
	for i := range c.Parents {
		slot := l.Fields[4+i*10 : 14+i*10]
		parent := bnCommit(api, bnWords(bnMintTag, l.Fields[:4], []frontend.Variable{i}, slot))
		if err := bnVerify(api, c.Key, c.Parents[i], parent); err != nil {
			return err
		}
	}
	api.AssertIsBoolean(l.Selected)
	selected := selectBytes(api, l.Selected, l.Fields[34:44], l.Fields[44:54])
	api.AssertIsEqual(c.Digest, bnCommit(api, bnWords(bnTokenTag, l.Fields[:4], selected)))
	return nil
}

func TestBNDirectTwoParentJoin(t *testing.T) {
	dir := os.Getenv("BN_MINT_PROOFS")
	if dir == "" {
		t.Skip("set BN_MINT_PROOFS, BN_MINT_PIN, LOCAL_CLAIMS and LOCAL_FIXTURE")
	}
	pin := os.Getenv("BN_MINT_PIN")
	b, err := hex.DecodeString(pin)
	if err != nil || len(b) != 32 {
		t.Fatal("provide the independently approved SHA-256 of mint.vk")
	}
	vk := native.NewVerifyingKey(ecc.BN254)
	if _, err := readAuthObject(filepath.Join(dir, "mint.vk"), vk, pin); err != nil {
		t.Fatal(err)
	}
	if _, err := bnVKNative(vk); err != nil {
		t.Fatal(err)
	}
	key, err := rec.ValueOfVerifyingKeyFixed[bn.G1Affine, bn.G2Affine, bn.GTEl](vk)
	if err != nil {
		t.Fatal(err)
	}
	parent, err := frontend.Compile(bnField, r1cs.NewBuilder, &sizeParent{Secret: make([]frontend.Variable, 1), Public: make([]frontend.Variable, 1)})
	if err != nil {
		t.Fatal(err)
	}
	local, err := localShape("merge")
	if err != nil {
		t.Fatal(err)
	}
	shape := bnDirectJoin{Local: bnPrivate(local, nil), Key: key}
	assignment := bnDirectJoin{}
	for i, name := range []string{"mint_a", "mint_b"} {
		shape.Parents[i] = rec.PlaceholderProof[bn.G1Affine, bn.G2Affine](parent)
		proof, err := bnImport(dir, name, vk)
		if err != nil {
			t.Fatalf("import %s: %v", name, err)
		}
		assignment.Parents[i], err = rec.ValueOfProof[bn.G1Affine, bn.G2Affine](proof)
		if err != nil {
			t.Fatal(err)
		}
	}
	claim, err := readLocalClaim(filepath.Join(os.Getenv("LOCAL_CLAIMS"), "merge.claim.json"))
	if err != nil {
		t.Fatal(err)
	}
	current, err := loadLocal(os.Getenv("LOCAL_FIXTURE"), "merge", claim)
	if err != nil {
		t.Fatal(err)
	}
	assignment.Local = bnPrivate(current, 1)
	assignment.Digest, err = bnExpected("merge", 1, current, [4]frontend.Variable{}, [2][10]frontend.Variable{})
	if err != nil {
		t.Fatal(err)
	}
	w, err := frontend.NewWitness(&assignment, bnField)
	if err != nil {
		t.Fatal(err)
	}
	start := time.Now()
	compiled, err := frontend.Compile(bnField, r1cs.NewBuilder, &shape)
	if err != nil {
		t.Fatal(err)
	}
	rows := compiled.GetNbConstraints()
	domain := bits.Len(uint(rows + compiled.GetNbPublicVariables() - 1))
	report := map[string]any{"mode": "direct two-mint-verifier plus signed 2-to-2 R1CS", "curve": "BN254", "constraints": rows, "domain_log2": domain, "compile_s": time.Since(start).Seconds(), "mint_vk_sha256": pin, "mint_proofs_verified_natively": 2, "public_inputs": compiled.GetNbPublicVariables() - 1, "commitments": len(compiled.GetCommitments().CommitmentIndexes()), "full_witness_solved": false, "setup": false}
	record := func() {
		if path := os.Getenv("BN_DIRECT_REPORT"); path != "" {
			if err := writeJSON(path, report); err != nil {
				t.Fatal(err)
			}
		}
	}
	record()
	t.Logf("direct full merge constraints=%d domain_log2=%d approved actual mint VK=%s", rows, domain, pin)
	if os.Getenv("BN_DIRECT_SOLVE") == "1" {
		start = time.Now()
		if err := compiled.IsSolved(w); err != nil {
			t.Fatal(err)
		}
		report["full_witness_solved"] = true
		report["solve_s"] = time.Since(start).Seconds()
		assignment.Parents[1] = assignment.Parents[0]
		w, err = frontend.NewWitness(&assignment, bnField)
		if err != nil {
			t.Fatal(err)
		}
		if compiled.IsSolved(w) == nil {
			t.Fatal("accepted duplicate detached proof")
		}
		report["duplicate_detached_proof_rejected"] = true
		record()
	}
}
