package main

import (
	"crypto/sha256"
	"fmt"
	"io"
	"math/big"
	"math/bits"
	"os"
	"path/filepath"
	"runtime"
	"runtime/debug"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	native "github.com/consensys/gnark/backend/groth16"

	"github.com/consensys/gnark/constraint"
	cs381 "github.com/consensys/gnark/constraint/bls12-381"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	bls "github.com/consensys/gnark/std/algebra/emulated/sw_bls12381"
	"github.com/consensys/gnark/std/math/emulated"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

type p23Proof = rec.Proof[bls.G1Affine, bls.G2Affine]
type p23VK = rec.VerifyingKey[bls.G1Affine, bls.G2Affine, bls.GTEl]
type p23VerifyOnly struct {
	Digests []frontend.Variable `gnark:",public"`
	Proofs  []p23Proof
	Key     p23VK `gnark:"-"`
}

func p23Verify(api frontend.API, key p23VK, proof p23Proof, digest frontend.Variable) error {
	f, err := emulated.NewField[bls.ScalarField](api)
	if err != nil {
		return err
	}
	pub := rec.Witness[bls.ScalarField]{Public: []emulated.Element[bls.ScalarField]{*f.FromBits(api.ToBinary(digest, api.Compiler().FieldBitLen())...)}}
	v, err := rec.NewVerifier[bls.ScalarField, bls.G1Affine, bls.G2Affine, bls.GTEl](api)
	if err != nil {
		return err
	}
	return v.AssertProof(key, proof, pub, rec.WithSubgroupCheck(), rec.WithCompleteArithmetic())
}
func (c *p23VerifyOnly) Define(api frontend.API) error {
	for i, p := range c.Proofs {
		if err := p23Verify(api, c.Key, p, c.Digests[i]); err != nil {
			return err
		}
	}
	return nil
}

type p23Join struct {
	Digest frontend.Variable `gnark:",public"`
	Local  bnLocal
	Proofs [2]p23Proof
	Key    p23VK       `gnark:"-"`
	meter  FlatCircuit `gnark:"-"`
}

func (c *p23Join) Define(api frontend.API) error {
	l := &c.Local
	if err := l.asLocal(3).withMarks(api, c.meter.mark); err != nil {
		return err
	}
	for i, p := range c.Proofs {
		slot := l.Fields[4+i*10 : 14+i*10]
		digest := bnCommit(api, bnWords(p23MintTag, l.Fields[:4], []frontend.Variable{i}, slot))
		if err := p23Verify(api, c.Key, p, digest); err != nil {
			return err
		}
	}
	c.meter.mark(api, "both-approved-mint-proofs")
	api.AssertIsBoolean(l.Selected)
	selected := selectBytes(api, l.Selected, l.Fields[34:44], l.Fields[44:54])
	api.AssertIsEqual(c.Digest, bnCommit(api, bnWords(p23TokenTag, l.Fields[:4], selected)))
	c.meter.mark(api, "selected-output")
	return nil
}

// The native BLS381 phase-two implementation special-cases 0, 1, -1 and 2.
func p23TermCosts(cs *cs381.R1CS) map[string]map[string]int {
	buckets := make([]string, len(cs.Coefficients))
	var value big.Int
	for i, c := range cs.Coefficients {
		switch uint32(i) {
		case constraint.CoeffIdZero:
			buckets[i] = "zero"
		case constraint.CoeffIdOne:
			buckets[i] = "one"
		case constraint.CoeffIdMinusOne:
			buckets[i] = "minus_one"
		case constraint.CoeffIdTwo:
			buckets[i] = "two"
		default:
			c.BigInt(&value)
			switch n := value.BitLen(); {
			case n <= 8:
				buckets[i] = "other_1_to_8_bits"
			case n <= 64:
				buckets[i] = "other_9_to_64_bits"
			default:
				buckets[i] = "other_65_to_255_bits"
			}
		}
	}
	names := [3]string{"A", "B", "C"}
	tally := [3]map[string]int{{}, {}, {}}
	it := cs.GetR1CIterator()
	for row := it.Next(); row != nil; row = it.Next() {
		for i, terms := range [3]constraint.LinearExpression{row.L, row.R, row.O} {
			for _, term := range terms {
				tally[i][buckets[term.CoeffID()]]++
				tally[i]["total"]++
			}
		}
	}
	out := map[string]map[string]int{}
	for i, n := range names {
		out[n] = tally[i]
	}
	return out
}

func TestP23Join(t *testing.T) {
	dir := os.Getenv("P23_OUT")
	if dir == "" {
		t.Skip("use run.py")
	}
	pin := os.Getenv("P23_MINT_PIN")
	if len(pin) != 64 {
		t.Fatal("approved mint VK pin required")
	}
	path := filepath.Join(dir, "mint.vk")
	if _, err := os.Stat(path); os.IsNotExist(err) {
		path += ".json"
	}
	vk, _, err := readP23VK(path, pin)
	if err != nil {
		t.Fatal(err)
	}
	if err = p23CheckReceiptABI(vk); err != nil {
		t.Fatal(err)
	}
	fixed, err := rec.ValueOfVerifyingKeyFixed[bls.G1Affine, bls.G2Affine, bls.GTEl](vk)
	if err != nil {
		t.Fatal(err)
	}
	small, err := frontend.Compile(p23Field, r1cs.NewBuilder, &sizeParent{Secret: make([]frontend.Variable, 1), Public: make([]frontend.Variable, 1)})
	if err != nil {
		t.Fatal(err)
	}
	local, err := p23Current("merge")
	if err != nil {
		t.Fatal(err)
	}
	sh, err := localShape("merge")
	if err != nil {
		t.Fatal(err)
	}
	shape := p23Join{Key: fixed, Local: bnPrivate(sh, nil)}
	const selected = 1
	output := local.PI[34+selected*10 : 44+selected*10]
	assignment := p23Join{Local: bnPrivate(local, selected)}
	outDigest, err := p23Open(bnWords(p23TokenTag, local.PI[:4], output))
	if err != nil {
		t.Fatal(err)
	}
	assignment.Digest = outDigest
	var digests []frontend.Variable
	for i, name := range []string{"mint_a", "mint_b"} {
		slot := local.PI[4+i*10 : 14+i*10]
		d, err := p23Open(bnWords(p23MintTag, local.PI[:4], []frontend.Variable{i}, slot))
		if err != nil {
			t.Fatal(err)
		}
		digests = append(digests, d)
		p := native.NewProof(ecc.BLS12_381)
		if _, err = readAuthObject(filepath.Join(dir, name+".proof"), p, ""); err != nil {
			t.Fatal(err)
		}
		pub, err := frontend.NewWitness(&p23Mint{Digest: d}, p23Field, frontend.PublicOnly())
		if err != nil {
			t.Fatal(err)
		}
		if err = native.Verify(p, vk, pub, rec.GetNativeVerifierOptions(p23Field, p23Field)); err != nil {
			t.Fatal(err)
		}
		assignment.Proofs[i], err = rec.ValueOfProof[bls.G1Affine, bls.G2Affine](p)
		if err != nil {
			t.Fatal(err)
		}
		shape.Proofs[i] = rec.PlaceholderProof[bls.G1Affine, bls.G2Affine](small)
	}
	report := map[string]any{"curve": "BLS12-381", "field_modulus": p23Field.String(), "backend": "gnark Groth16 with BSB22", "approved_mint_vk_sha256": pin, "independently_verified_mint_proofs": 2, "target_vout": output[2], "target_amount": output[4], "input_wire_tx_bytes": len(local.Raw), "input_signature_script_bytes": 73 * len(local.OwnerY), "target_digest": outDigest.String(), "outer_proof_generated": false}
	save := func() {
		if err := writeJSON(filepath.Join(dir, "join.json"), report); err != nil {
			t.Fatal(err)
		}
	}
	runMode := os.Getenv("P23_CHECK_MODE")
	if runMode != "controls" {
		t.Log("compiling full signed join with both authentic fixed-key verifiers")
		start := time.Now()
		cs, err := frontend.Compile(p23Field, r1cs.NewBuilder, &shape)
		if err != nil {
			t.Fatal(err)
		}
		r := cs.GetNbConstraints()
		report["compile_s"], report["constraints"], report["gnark_log2_domain"] = time.Since(start).Seconds(), r, bits.Len(uint(r-1))
		// Snapshot the retained circuit after collection, before serialization or solving.
		debug.FreeOSMemory()
		var mem runtime.MemStats
		runtime.ReadMemStats(&mem)
		report["post_compile_gc_heap_alloc_bytes"] = mem.HeapAlloc
		if b, e := os.ReadFile("/proc/self/status"); e == nil {
			for _, line := range strings.Split(string(b), "\n") {
				if fields := strings.Fields(line); len(fields) == 3 && fields[0] == "VmRSS:" {
					if kib, e := strconv.ParseUint(fields[1], 10, 64); e == nil {
						report["post_compile_gc_process_rss_bytes"] = 1024 * kib
					}
				}
			}
		}
		ni, ns, np := cs.GetNbVariables()
		report["compiled_wires"] = map[string]int{"internal": ni, "secret": ns, "public_including_one": np, "total": ni + ns + np}
		h := sha256.New()
		var dst io.Writer = h
		exportPath := os.Getenv("P23_EXPORT")
		if exportPath != "" {
			if err := os.MkdirAll(exportPath, 0700); err != nil {
				t.Fatal(err)
			}
			f, err := os.Create(filepath.Join(exportPath, "join.gnark.r1cs"))
			if err != nil {
				t.Fatal(err)
			}
			defer f.Close()
			dst = io.MultiWriter(f, h)
		}
		encoded, err := cs.WriteTo(dst)
		if err != nil {
			t.Fatal(err)
		}
		report["r1cs_bytes"], report["r1cs_sha256"] = encoded, fmt.Sprintf("%x", h.Sum(nil))
		report["public_scalars"], report["immediate_marks"] = cs.GetNbPublicVariables()-1, shape.meter.marks
		var private, public []int
		for _, c := range cs.GetCommitments().(constraint.Groth16Commitments) {
			private = append(private, len(c.PrivateCommitted))
			public = append(public, len(c.PublicAndCommitmentCommitted))
		}
		report["bsb22_private_wire_counts"], report["bsb22_public_or_commitment_wire_counts"] = private, public
		save()
		w, err := frontend.NewWitness(&assignment, p23Field)
		if err != nil {
			t.Fatal(err)
		}
		report["phase2_term_counts"] = p23TermCosts(cs.(*cs381.R1CS))
		var witnessDst io.Writer = io.Discard
		if exportPath != "" {
			f, err := os.Create(filepath.Join(exportPath, "join.private.wtns"))
			if err != nil {
				t.Fatal(err)
			}
			defer f.Close()
			witnessDst = f
		}
		n, err := w.WriteTo(witnessDst)
		if err != nil {
			t.Fatal(err)
		}
		report["encoded_witness_bytes"] = n
		start = time.Now()
		if err = cs.IsSolved(w); err != nil {
			t.Fatal(err)
		}
		report["valid_compiled_witness"], report["solve_s"] = true, time.Since(start).Seconds()
		wrong := assignment
		wrong.Proofs[1] = wrong.Proofs[0]
		wrongW, err := frontend.NewWitness(&wrong, p23Field)
		if err != nil {
			t.Fatal(err)
		}
		if err = cs.IsSolved(wrongW); err == nil {
			t.Fatal("accepted same proof in both parent slots")
		}
		report["repeated_parent_receipt_rejected"] = true
		save()
		t.Logf("full signed join rows=%d, valid witness solved; duplicate parent rejected", r)
		cs = nil
		debug.FreeOSMemory()
	}
	if runMode == "full-only" {
		return
	}
	controls := map[string]any{"curve": "BLS12-381", "parent_inputs": 1, "parent_commitments": 1, "approved_mint_vk_sha256": pin, "with_complete_arithmetic": true, "with_subgroup_check": true}
	for _, n := range []int{1, 2} {
		ctl := p23VerifyOnly{Key: fixed, Proofs: shape.Proofs[:n], Digests: make([]frontend.Variable, n)}
		cs, err := frontend.Compile(p23Field, r1cs.NewBuilder, &ctl)
		if err != nil {
			t.Fatal(err)
		}
		w, err := frontend.NewWitness(&p23VerifyOnly{Proofs: assignment.Proofs[:n], Digests: digests[:n]}, p23Field)
		if err != nil {
			t.Fatal(err)
		}
		if err = cs.IsSolved(w); err != nil {
			t.Fatal(err)
		}
		label := []string{"", "one_parent", "two_parents"}[n]
		controls[label] = map[string]any{"constraints": cs.GetNbConstraints(), "gnark_log2_domain": bits.Len(uint(cs.GetNbConstraints() - 1)), "solved": true}
		if err = writeJSON(filepath.Join(dir, "controls.json"), controls); err != nil {
			t.Fatal(err)
		}
		cs = nil
		debug.FreeOSMemory()
	}
}
