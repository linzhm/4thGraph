package main

import (
	"fmt"
	"io"
	"math/bits"
	"os"
	"path/filepath"
	"runtime"
	"syscall"
	"testing"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	native "github.com/consensys/gnark/backend/groth16"

	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	bls "github.com/consensys/gnark/std/algebra/emulated/sw_bls12381"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

type p23Next struct {
	Digest frontend.Variable `gnark:",public"`
	Local  bnLocal
	Parent p23Proof
	Key    p23VK `gnark:"-"`
}

func (c *p23Next) Define(api frontend.API) error {
	l := &c.Local
	if err := l.asLocal(4).Define(api); err != nil {
		return err
	}
	// The signed next vin, Script state and spent output amount determine every
	// field in this opening. The parent proof has the merged output as its PI.
	pred := bnCommit(api, bnWords(p23TokenTag, l.Fields[:4], l.Fields[4:14]))
	if err := p23Verify(api, c.Key, c.Parent, pred); err != nil {
		return err
	}
	api.AssertIsBoolean(l.Selected)
	sel := selectBytes(api, l.Selected, l.Fields[34:44], l.Fields[44:54])
	api.AssertIsEqual(c.Digest, bnCommit(api, bnWords(p23TokenTag, l.Fields[:4], sel)))
	return nil
}
func TestP23Next(t *testing.T) {
	actionStart := time.Now()
	var usageStart syscall.Rusage
	_ = syscall.Getrusage(syscall.RUSAGE_SELF, &usageStart)
	dir := os.Getenv("P23_OUT")
	if dir == "" {
		t.Skip("use run.py")
	}
	pin := os.Getenv("P23_MERGE_PIN")
	if len(pin) != 64 {
		t.Fatal("independently approved predecessor VK pin required")
	}
	vk, _, err := readP23VK(os.Getenv("P23_MERGE_VK"), pin)
	if err != nil {
		t.Fatal(err)
	}
	if err = p23CheckReceiptABI(vk); err != nil {
		t.Fatal(err)
	}
	key, err := rec.ValueOfVerifyingKeyFixed[bls.G1Affine, bls.G2Affine, bls.GTEl](vk)
	if err != nil {
		t.Fatal(err)
	}
	small, err := frontend.Compile(p23Field, r1cs.NewBuilder, &sizeParent{Secret: make([]frontend.Variable, 1), Public: make([]frontend.Variable, 1)})
	if err != nil {
		t.Fatal(err)
	}
	sh, err := localShape("next")
	if err != nil {
		t.Fatal(err)
	}
	c := p23Next{Local: bnPrivate(sh, nil), Parent: rec.PlaceholderProof[bls.G1Affine, bls.G2Affine](small), Key: key}
	report := map[string]any{"curve": "BLS12-381", "backend": "gnark with BSB22", "predecessor_vk_sha256": pin, "outer_proof_generated": false, "predecessor_receipt_verified": false}
	var w frontend.Circuit
	sizeOnly := os.Getenv("P23_NEXT_SIZE_ONLY") == "1"
	report["sizing_only_without_parent_receipt"] = sizeOnly
	if sizeOnly {
		report["key_role"] = "explicitly supplied arity-matched VK; no signed history proof consumed"
	} else {
		report["key_role"] = "recipient-approved signed merge VK"
	}
	if !sizeOnly {
		l, err := p23Current("next")
		if err != nil {
			t.Fatal(err)
		}
		if len(l.Parents) != 0 {
			t.Fatal("transfer must accept only the current transaction")
		}
		prevDigest, err := p23Open(bnWords(p23TokenTag, l.PI[:4], l.PI[4:14]))
		if err != nil {
			t.Fatal(err)
		}
		const selected = 0
		output := l.PI[34+selected*10 : 44+selected*10]
		target, err := p23Open(bnWords(p23TokenTag, l.PI[:4], output))
		if err != nil {
			t.Fatal(err)
		}
		pub, err := frontend.NewWitness(&p23Join{Digest: prevDigest}, p23Field, frontend.PublicOnly())
		if err != nil {
			t.Fatal(err)
		}
		proof := native.NewProof(ecc.BLS12_381)
		raw, err := readAuthObject(os.Getenv("P23_MERGE_PROOF"), proof, "")
		if err != nil {
			t.Fatal(err)
		}
		if err = native.Verify(proof, vk, pub, rec.GetNativeVerifierOptions(p23Field, p23Field)); err != nil {
			t.Fatalf("predecessor proof rejected against signed next input: %v", err)
		}
		p, err := rec.ValueOfProof[bls.G1Affine, bls.G2Affine](proof)
		if err != nil {
			t.Fatal(err)
		}
		w = &p23Next{Digest: target, Local: bnPrivate(l, selected), Parent: p}
		report["predecessor_receipt_verified"] = true
		report["parent_proof_bytes"], report["previous_raw_transaction_bytes"] = len(raw), 0
		report["current_raw_bytes"], report["target_vout"], report["target_amount"] = len(l.Raw), output[2], output[4]
		report["target_digest"] = target.String()
	}
	start := time.Now()
	cs, err := frontend.Compile(p23Field, r1cs.NewBuilder, &c)
	if err != nil {
		t.Fatal(err)
	}
	report["compile_s"], report["constraints"], report["gnark_log2_domain"] = time.Since(start).Seconds(), cs.GetNbConstraints(), bits.Len(uint(cs.GetNbConstraints()-1))
	if w != nil {
		witness, err := frontend.NewWitness(w, p23Field)
		if err != nil {
			t.Fatal(err)
		}
		solving := time.Now()
		if err = cs.IsSolved(witness); err != nil {
			t.Fatal(err)
		}
		report["solve_s"] = time.Since(solving).Seconds()
		report["valid_compiled_witness"] = true
		n, err := witness.WriteTo(io.Discard)
		if err != nil {
			t.Fatal(err)
		}
		report["encoded_witness_bytes"] = n
		if export := os.Getenv("P23_EXPORT"); export != "" {
			if err = os.MkdirAll(export, 0700); err != nil {
				t.Fatal(err)
			}
			if _, err = saveBNObject(filepath.Join(export, "next.gnark.r1cs"), cs); err != nil {
				t.Fatal(err)
			}
			if _, err = saveBNObject(filepath.Join(export, "next.private.wtns"), witness); err != nil {
				t.Fatal(err)
			}
		}
		if os.Getenv("P23_ISSUE_TEST_NEXT") == "1" {
			// Local experimental parameters for this stage only. Degree and
			// parent-key provenance do not make this a Cardano-derived VK.
			if _, err := os.Stat(filepath.Join(dir, "next.vk")); !os.IsNotExist(err) {
				t.Fatal("use a fresh output directory for local next test setup")
			}
			begin := time.Now()
			pk, outVK, err := native.Setup(cs)
			if err != nil {
				t.Fatal(err)
			}
			report["local_test_setup_s"] = time.Since(begin).Seconds()
			// Freeze the receiver-program identity at setup, before there is
			// any outgoing payment proof to influence which key is approved.
			vkraw, err := bytesOf(outVK)
			if err != nil {
				t.Fatal(err)
			}
			if _, err = saveBNObject(filepath.Join(dir, "next.vk"), outVK); err != nil {
				t.Fatal(err)
			}
			params := map[string]any{"stage": "next", "source": "fresh native local test setup", "phase": "before_proving", "vk_sha256": checksum(vkraw), "approved_parent_vk_sha256": pin, "constraints": cs.GetNbConstraints()}
			if err = writeJSON(filepath.Join(dir, "next.setup.json"), params); err != nil {
				t.Fatal(err)
			}
			begin = time.Now()
			receipt, err := native.Prove(cs, pk, witness, rec.GetNativeProverOptions(p23Field, p23Field))
			if err != nil {
				t.Fatal(err)
			}
			report["native_prove_s"] = time.Since(begin).Seconds()
			pub, err := witness.Public()
			if err != nil {
				t.Fatal(err)
			}
			begin = time.Now()
			if err = native.Verify(receipt, outVK, pub, rec.GetNativeVerifierOptions(p23Field, p23Field)); err != nil {
				t.Fatal(err)
			}
			report["native_verify_s"] = time.Since(begin).Seconds()
			pkN, err := pk.WriteTo(io.Discard)
			if err != nil {
				t.Fatal(err)
			}
			report["local_proving_key_compressed_bytes"] = pkN
			n, err := saveBNObject(filepath.Join(dir, "next.proof"), receipt)
			if err != nil {
				t.Fatal(err)
			}
			report["proof_bytes"], report["vk_sha256"], report["vk_bytes"] = n, checksum(vkraw), len(vkraw)
			report["outer_proof_generated"] = true
			report["next_key_source"] = "fresh native.Setup local test; independently pin this VK if used for cold test"
		}

	}
	name := "next.json"
	if sizeOnly {
		name = "next-shape.json"
	}
	report["cpu_workers"] = runtime.GOMAXPROCS(0)
	report["process_peak_rss_kib"] = rssKiB()
	report["action_wall_s"] = time.Since(actionStart).Seconds()
	var usageEnd syscall.Rusage
	if syscall.Getrusage(syscall.RUSAGE_SELF, &usageEnd) == nil {
		report["action_cpu_user_s"] = float64(usageEnd.Utime.Nano()-usageStart.Utime.Nano()) / 1e9
		report["action_cpu_sys_s"] = float64(usageEnd.Stime.Nano()-usageStart.Stime.Nano()) / 1e9
	}
	if err := writeJSON(filepath.Join(dir, name), report); err != nil {
		t.Fatal(err)
	}
	fmt.Printf("current-only next constraints=%d, validated predecessor=%v\n", cs.GetNbConstraints(), !sizeOnly)
}
