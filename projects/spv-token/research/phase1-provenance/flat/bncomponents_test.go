package main

import (
	"os"
	"path/filepath"
	"runtime"
	"testing"

	"github.com/consensys/gnark-crypto/ecc"
	native "github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	bn "github.com/consensys/gnark/std/algebra/emulated/sw_bn254"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

type bnProofControl struct {
	Digest frontend.Variable `gnark:",public"`
	Proof  bnProof
	Key    bnVK `gnark:"-"`
}

func (c *bnProofControl) Define(api frontend.API) error {
	return bnVerify(api, c.Key, c.Proof, c.Digest)
}

type bnLocalControl struct {
	Digest frontend.Variable `gnark:",public"`
	Local  bnLocal
	meter  FlatCircuit `gnark:"-"`
}

func (c *bnLocalControl) Define(api frontend.API) error {
	l := &c.Local
	if err := l.asLocal(3).withMarks(api, c.meter.mark); err != nil {
		return err
	}
	api.AssertIsBoolean(l.Selected)
	sel := selectBytes(api, l.Selected, l.Fields[34:44], l.Fields[44:54])
	api.AssertIsEqual(c.Digest, bnCommit(api, bnWords(bnTokenTag, l.Fields[:4], sel)))
	c.meter.mark(api, "selected-token-MiMC")
	return nil
}

// These two controls measure disjoint tasks independently. Neither is a
// standalone certificate of provenance. Deferred costs are recorded separately.
func TestBNProofComponents(t *testing.T) {
	dir := os.Getenv("BN_MINT_PROOFS")
	if dir == "" {
		t.Skip("set BN_MINT_PROOFS, BN_MINT_PIN, LOCAL_CLAIMS and LOCAL_FIXTURE")
	}
	pin := os.Getenv("BN_MINT_PIN")
	if len(pin) != 64 {
		t.Fatal("expected real mint VK pin")
	}
	key := native.NewVerifyingKey(ecc.BN254)
	if _, err := readAuthObject(filepath.Join(dir, "mint.vk"), key, pin); err != nil {
		t.Fatal(err)
	}
	if _, err := bnVKNative(key); err != nil {
		t.Fatal(err)
	}
	static, err := rec.ValueOfVerifyingKeyFixed[bn.G1Affine, bn.G2Affine, bn.GTEl](key)
	if err != nil {
		t.Fatal(err)
	}
	parent, err := frontend.Compile(bnField, r1cs.NewBuilder, &sizeParent{Secret: make([]frontend.Variable, 1), Public: make([]frontend.Variable, 1)})
	if err != nil {
		t.Fatal(err)
	}
	shape := bnProofControl{Key: static, Proof: rec.PlaceholderProof[bn.G1Affine, bn.G2Affine](parent)}
	verifier, err := frontend.Compile(bnField, r1cs.NewBuilder, &shape)
	if err != nil {
		t.Fatal(err)
	}
	claim, err := readLocalClaim(filepath.Join(os.Getenv("LOCAL_CLAIMS"), "merge.claim.json"))
	if err != nil {
		t.Fatal(err)
	}
	l, err := loadLocal(os.Getenv("LOCAL_FIXTURE"), "merge", claim)
	if err != nil {
		t.Fatal(err)
	}
	for i, name := range []string{"mint_a", "mint_b"} {
		p, err := bnImport(dir, name, key)
		if err != nil {
			t.Fatal(err)
		}
		rp, err := rec.ValueOfProof[bn.G1Affine, bn.G2Affine](p)
		if err != nil {
			t.Fatal(err)
		}
		begin := 4 + i*10
		d, err := bnOpen(bnWords(bnMintTag, l.PI[:4], []frontend.Variable{i}, l.PI[begin:begin+10]))
		if err != nil {
			t.Fatal(err)
		}
		w, err := frontend.NewWitness(&bnProofControl{Digest: d, Proof: rp}, bnField)
		if err != nil {
			t.Fatal(err)
		}
		if err = verifier.IsSolved(w); err != nil {
			t.Fatal(err)
		}
	}
	report := map[string]any{"curve": "BN254", "backend": "gnark v0.16.5 Groth16 R1CS", "real_mint_vk": pin, "parent_public_scalars": 1, "parent_commitments": 1, "full_fixed_parent_verifier_r1cs": verifier.GetNbConstraints(), "authentic_parent_witnesses_solved": 2}
	verifier = nil
	runtime.GC()
	merge, err := localShape("merge")
	if err != nil {
		t.Fatal(err)
	}
	c := bnLocalControl{Local: bnPrivate(merge, nil)}
	cs, err := frontend.Compile(bnField, r1cs.NewBuilder, &c)
	if err != nil {
		t.Fatal(err)
	}
	d, err := bnExpected("merge", 1, l, [4]frontend.Variable{}, [2][10]frontend.Variable{})
	if err != nil {
		t.Fatal(err)
	}
	w, err := frontend.NewWitness(&bnLocalControl{Local: bnPrivate(l, 1), Digest: d}, bnField)
	if err != nil {
		t.Fatal(err)
	}
	if err = cs.IsSolved(w); err != nil {
		t.Fatal(err)
	}
	diff := map[string]int{}
	prev := 0
	for _, m := range c.meter.marks {
		diff[m.Step] = m.Rows - prev
		prev = m.Rows
	}
	report["local_no_parent_selected_token_r1cs"] = cs.GetNbConstraints()
	report["local_complete_signed_merge_witness_solved"] = true
	report["local_immediate_delta"] = diff
	report["local_immediate_marks"] = c.meter.marks
	report["local_deferred"] = cs.GetNbConstraints() - prev
	if out := os.Getenv("BN_COMPONENT_REPORT"); out != "" {
		if err = writeJSON(out, report); err != nil {
			t.Fatal(err)
		}
	}
	t.Logf("fixed verifier=%d local=%d local deferred=%d", report["full_fixed_parent_verifier_r1cs"], cs.GetNbConstraints(), cs.GetNbConstraints()-prev)
}
