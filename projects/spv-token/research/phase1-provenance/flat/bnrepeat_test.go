package main

import (
	"math/big"
	"math/bits"
	"os"
	"path/filepath"
	"testing"

	native "github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/constraint"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	bn "github.com/consensys/gnark/std/algebra/emulated/sw_bn254"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

type bnKeyProbe struct {
	Key      bnVK
	Expected frontend.Variable `gnark:",public"`
}

func (p *bnKeyProbe) Define(api frontend.API) error {
	d, err := bnKeyCommit(api, &p.Key)
	if err != nil {
		return err
	}
	api.AssertIsEqual(d, p.Expected)
	return nil
}
func TestBNRepeatKeyHash(t *testing.T) {
	cc, k, err := bnSource("next", "")
	if err != nil {
		t.Fatal(err)
	}
	expected, err := bnVKNative(k)
	if err != nil {
		t.Fatal(err)
	}
	shape := bnKeyProbe{Key: rec.PlaceholderVerifyingKey[bn.G1Affine, bn.G2Affine, bn.GTEl](cc)}
	cs, err := frontend.Compile(bnField, r1cs.NewBuilder, &shape)
	if err != nil {
		t.Fatal(err)
	}
	dk, err := rec.ValueOfVerifyingKey[bn.G1Affine, bn.G2Affine, bn.GTEl](k)
	if err != nil {
		t.Fatal(err)
	}
	assign := bnKeyProbe{Key: dk, Expected: expected}
	w, err := frontend.NewWitness(&assign, bnField)
	if err != nil {
		t.Fatal(err)
	}
	if err = cs.IsSolved(w); err != nil {
		t.Fatalf("VK encoding/subgroups: %v", err)
	}
	// Both G2 points are valid. Swapping their roles changes the authenticated VK.
	assign.Key.G2.DeltaNeg, assign.Key.G2.GammaNeg = assign.Key.G2.GammaNeg, assign.Key.G2.DeltaNeg
	w, err = frontend.NewWitness(&assign, bnField)
	if err != nil {
		t.Fatal(err)
	}
	if cs.IsSolved(w) == nil {
		t.Fatal("changed VK accepted")
	}
	assign.Key.PublicAndCommitmentCommitted = [][]int{{1}}
	if _, err = bnKeyCoords(&assign.Key); err == nil {
		t.Fatal("unsupported commitment metadata accepted")
	}
	t.Logf("VK encoding and subgroup checks in isolation: %d constraints", cs.GetNbConstraints())
}

func TestBNRepeatSize(t *testing.T) {
	if os.Getenv("SPV_BN_REPEAT_SIZE") != "1" {
		t.Skip("set SPV_BN_REPEAT_SIZE=1 for full representative R1CS sizing")
	}
	cc, k, err := bnSource("next", "")
	if err != nil {
		t.Fatal(err)
	}
	shape, err := newBNRepeatShape(cc, k)
	if err != nil {
		t.Fatal(err)
	}
	cs, err := frontend.Compile(bnField, r1cs.NewBuilder, shape)
	if err != nil {
		t.Fatal(err)
	}
	commits := cs.GetCommitments().(constraint.Groth16Commitments)
	meta := commits.GetPublicAndCommitmentCommitted(commits.CommitmentIndexes(), cs.GetNbPublicVariables())
	if cs.GetNbPublicVariables() != 2 || len(meta) != 1 || len(meta[0]) != 0 {
		t.Fatalf("own key profile does not close: %v", meta)
	}
	t.Logf("BN_REPEAT constraints=%d domain_log2=%d public=1 commitment=1 public_commit_indexes=%v", cs.GetNbConstraints(), bits.Len(uint(cs.GetNbConstraints()+cs.GetNbPublicVariables()-1)), meta)
}

// The temporary parent relations exercise the two dynamic verifier branches
// with genuine Groth16 proofs and signed current transactions. They do not
// certify historical authorization. This test does not write a transfer proof.
type bnTestOpening struct {
	Digest frontend.Variable `gnark:",public"`
	A, B   frontend.Variable
}

func (c *bnTestOpening) Define(api frontend.API) error {
	api.AssertIsEqual(api.Add(api.Mul(c.A, c.A), c.B), c.Digest)
	committed, err := api.(frontend.Committer).Commit(c.A, c.B)
	if err != nil {
		return err
	}
	api.AssertIsDifferent(committed, 0)
	return nil
}
func TestBNRepeatWiring(t *testing.T) {
	if os.Getenv("SPV_BN_REPEAT_WIRING") != "1" {
		t.Skip("set SPV_BN_REPEAT_WIRING=1, LOCAL_FIXTURE and LOCAL_CLAIMS")
	}
	ccs, err := frontend.Compile(bnField, r1cs.NewBuilder, &bnTestOpening{})
	if err != nil {
		t.Fatal(err)
	}
	basePK, baseVK, err := native.Setup(ccs)
	if err != nil {
		t.Fatal(err)
	}
	recurPK, recurVK, err := native.Setup(ccs)
	if err != nil {
		t.Fatal(err)
	}
	shape, err := newBNRepeatShape(ccs, baseVK)
	if err != nil {
		t.Fatal(err)
	}
	complete, err := frontend.Compile(bnField, r1cs.NewBuilder, shape)
	if err != nil {
		t.Fatal(err)
	}
	for i, name := range []string{"next", "roll"} {
		claim, err := readLocalClaim(filepath.Join(os.Getenv("LOCAL_CLAIMS"), name+".claim.json"))
		if err != nil {
			t.Fatal(err)
		}
		current, err := loadLocal(os.Getenv("LOCAL_FIXTURE"), name, claim)
		if err != nil {
			t.Fatal(err)
		}
		var prev [14]frontend.Variable
		copy(prev[:], current.PI[:14])
		vk, pk := baseVK, basePK
		digest, err := bnReceiveDigest("merge", prev, 0)
		if i == 1 {
			vk, pk = recurVK, recurPK
			digest, err = bnRepeatReceiveDigest(prev, recurVK)
		}
		if err != nil {
			t.Fatal(err)
		}
		w, err := frontend.NewWitness(&bnTestOpening{Digest: digest, A: 2, B: new(big.Int).Sub(digest, big.NewInt(4))}, bnField)
		if err != nil {
			t.Fatal(err)
		}
		pp, err := native.Prove(ccs, pk, w, rec.GetNativeProverOptions(bnField, bnField))
		if err != nil {
			t.Fatal(err)
		}
		a, err := newBNRepeatAssignment(current, 0, i == 1, recurVK, vk, pp)
		if err != nil {
			t.Fatal(err)
		}
		w, err = frontend.NewWitness(a, bnField)
		if err != nil {
			t.Fatal(err)
		}
		if err = complete.IsSolved(w); err != nil {
			t.Fatalf("genuine %s transaction and test parent proof: %v", name, err)
		}
		// Both keys and the predecessor proof are genuine. The opposite branch
		// is inconsistent with the authenticated parent policy.
		a.Recurrent = 1 - i
		w, err = frontend.NewWitness(a, bnField)
		if err != nil {
			t.Fatal(err)
		}
		if complete.IsSolved(w) == nil {
			t.Fatalf("%s accepted opposite parent-key policy", name)
		}
		t.Logf("%s signed fixture and test parent solved; changed key branch rejected", name)
	}
}
