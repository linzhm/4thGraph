package main

import (
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"math/big"
	"math/bits"
	"os"
	"path/filepath"
	"runtime"
	"syscall"
	"testing"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	native381 "github.com/consensys/gnark-crypto/ecc/bls12-381"
	native "github.com/consensys/gnark/backend/groth16"
	g381 "github.com/consensys/gnark/backend/groth16/bls12-381"
	"github.com/consensys/gnark/constraint"
	"github.com/consensys/gnark/constraint/solver"
	"github.com/consensys/gnark/frontend"
	fcs "github.com/consensys/gnark/frontend/cs"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	bls "github.com/consensys/gnark/std/algebra/emulated/sw_bls12381"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

const originTag = "4GL1/BLS381/origin-2x2/v1"

type originOpening struct {
	Context [4]frontend.Variable
	Inputs  [2][10]frontend.Variable
	Outputs [2][8]frontend.Variable
}

func (o *originOpening) words() []frontend.Variable {
	return bnWords(originTag, o.Context[:], o.Inputs[0][:], o.Inputs[1][:], o.Outputs[0][:], o.Outputs[1][:])
}

type originCircuit struct {
	Effect frontend.Variable `gnark:",public"`
	Open   originOpening
	Proofs [2]p23Proof
	Keys   [2]p23VK    `gnark:"-"`
	meter  FlatCircuit `gnark:"-"`
}

func (c *originCircuit) Define(api frontend.API) error {
	o := &c.Open
	for _, word := range o.Context {
		api.ToBinary(word, 128)
	}
	for _, s := range o.Inputs {
		for j, w := range bnSlotWidths {
			api.ToBinary(s[j], w)
		}
		api.AssertIsEqual(s[6], 2)
		api.AssertIsBoolean(api.Sub(s[7], 2))
	}
	sameID := api.Mul(api.IsZero(api.Sub(o.Inputs[0][0], o.Inputs[1][0])), api.IsZero(api.Sub(o.Inputs[0][1], o.Inputs[1][1])))
	api.AssertIsEqual(api.Mul(sameID, api.IsZero(api.Sub(o.Inputs[0][2], o.Inputs[1][2]))), 0)
	for i, s := range o.Outputs {
		for j, w := range bnSlotWidths[2:] {
			api.ToBinary(s[j], w)
		}
		api.AssertIsEqual(s[0], i)
		api.AssertIsEqual(s[4], 2)
		api.AssertIsBoolean(api.Sub(s[5], 2))
	}
	api.AssertIsEqual(c.Effect, bnCommit(api, o.words()))
	c.meter.mark(api, "opening-and-complete-ordered-effect")
	for i := range c.Proofs {
		input := bnCommit(api, bnWords(p23TokenTag, o.Context[:], o.Inputs[i][:]))
		if err := p23Verify(api, c.Keys[i], c.Proofs[i], input); err != nil {
			return err
		}
		c.meter.mark(api, fmt.Sprintf("approved-parent-%d", i))
	}
	return nil
}

func originDiag(mod *big.Int, _ []*big.Int, out []*big.Int) error {
	n, e := rand.Int(rand.Reader, new(big.Int).Sub(mod, big.NewInt(1)))
	if e == nil {
		out[0].Add(n, big.NewInt(1))
	}
	return e
}

func TestCanonicalOrigin(t *testing.T) {
	out := os.Getenv("ORIGIN_OUT")
	if out == "" {
		t.Skip("use run.sh")
	}
	begin := time.Now()
	read := func(f string) []byte {
		b, e := os.ReadFile(f)
		if e != nil {
			t.Fatal(e)
		}
		return b
	}
	evidence := filepath.Join(os.Getenv("ORIGIN_LAB"), "versions/lab-v1/p23/native381")
	card := os.Getenv("ORIGIN_CARDANO")
	var a originCircuit
	if e := json.Unmarshal(read(os.Getenv("ORIGIN_OPENING")), &a.Open); e != nil {
		t.Fatal(e)
	}
	scalar, e := p23Open(a.Open.words())
	if e != nil {
		t.Fatal(e)
	}
	a.Effect = scalar
	report := map[string]any{"curve": "BLS12-381 in BLS12-381", "fixed_profile": "2 token vin, 2 token vout, 0 native input/change, current wire 494 bytes", "new_setup": false, "new_proof": false, "scalar": scalar.String(), "current_signed_bytes": 494, "current_wire_bytes_in_circuit": 0, "approved_parent_count": 2, "outputs_bound": 2, "cpu_workers": runtime.GOMAXPROCS(0)}
	save := func() {
		var u syscall.Rusage
		if e := syscall.Getrusage(syscall.RUSAGE_SELF, &u); e != nil {
			t.Fatal(e)
		}
		report["rss_peak_kib"] = u.Maxrss
		report["cpu_seconds"] = float64(u.Utime.Sec+u.Stime.Sec) + float64(u.Utime.Usec+u.Stime.Usec)/1e6
		report["wall_seconds"] = time.Since(begin).Seconds()
		b, e := json.MarshalIndent(report, "", "  ")
		if e != nil {
			t.Fatal(e)
		}
		if e = os.WriteFile(filepath.Join(out, "measured.json"), append(b, 10), 0600); e != nil {
			t.Fatal(e)
		}
	}
	abi, e := frontend.Compile(p23Field, r1cs.NewBuilder, &sizeParent{Secret: make([]frontend.Variable, 1), Public: make([]frontend.Variable, 1)})
	if e != nil {
		t.Fatal(e)
	}
	shape := originCircuit{}
	var parents []any
	for i, in := range []struct{ vk, pin, proof string }{
		{"cardano-merge/join.vk.json", "a29c4a2aea9c3dcb8a182e9e64210ddc2bc0d6e734f98fa3367a40290af5bf42", filepath.Join(card, "merge0/merge0.proof")},
		{"local-next/next.vk.json", "098126bbe92e989635ef492310a4c5f27dc2cb0b340660daa260ffffd833ff22", filepath.Join(evidence, "local-next/next.proof")},
	} {
		key, _, err := readP23VK(filepath.Join(evidence, in.vk), in.pin)
		if err != nil {
			t.Fatal(err)
		}
		if err = p23CheckReceiptABI(key); err != nil {
			t.Fatal(err)
		}
		shape.Keys[i], err = rec.ValueOfVerifyingKeyFixed[bls.G1Affine, bls.G2Affine, bls.GTEl](key)
		if err != nil {
			t.Fatal(err)
		}
		shape.Proofs[i] = rec.PlaceholderProof[bls.G1Affine, bls.G2Affine](abi)
		p := native.NewProof(ecc.BLS12_381)
		b, err := readAuthObject(in.proof, p, "")
		if err != nil {
			t.Fatal(err)
		}
		d, err := p23Open(bnWords(p23TokenTag, a.Open.Context[:], a.Open.Inputs[i][:]))
		if err != nil {
			t.Fatal(err)
		}
		pub, err := frontend.NewWitness(&originCircuit{Effect: d}, p23Field, frontend.PublicOnly())
		if err != nil {
			t.Fatal(err)
		}
		tick := time.Now()
		if err = native.Verify(p, key, pub, rec.GetNativeVerifierOptions(p23Field, p23Field)); err != nil {
			t.Fatal(err)
		}
		parents = append(parents, map[string]any{"vin": i, "amount": a.Open.Inputs[i][4], "approved_vk": in.pin, "parent_pi": d.String(), "proof_sha256": fmt.Sprintf("%x", sha256.Sum256(b)), "proof_bytes": len(b), "native_verify_s": time.Since(tick).Seconds()})
		a.Proofs[i], err = rec.ValueOfProof[bls.G1Affine, bls.G2Affine](p)
		if err != nil {
			t.Fatal(err)
		}
	}
	report["parents"] = parents
	save()
	tick := time.Now()
	cs, e := frontend.Compile(p23Field, r1cs.NewBuilder, &shape)
	if e != nil {
		t.Fatal(e)
	}
	r := cs.GetNbConstraints()
	report["constraints"] = r
	report["groth16_log_domain"] = bits.Len(uint(r + cs.GetNbPublicVariables() - 1))
	report["public_scalars"] = cs.GetNbPublicVariables() - 1
	report["private_commitments"] = len(cs.GetCommitments().CommitmentIndexes())
	report["compile_seconds"] = time.Since(tick).Seconds()
	report["immediate_marks"] = shape.meter.marks
	report["deferred_rows"] = r - shape.meter.marks[len(shape.meter.marks)-1].Rows
	save()
	t.Logf("compiled %d rows", r)
	solve := func(wit *originCircuit, want bool, label string) {
		w, err := frontend.NewWitness(wit, p23Field)
		if err != nil {
			t.Fatal(err)
		}
		n, err := w.WriteTo(io.Discard)
		if err != nil {
			t.Fatal(err)
		}
		begin := time.Now()
		err = cs.IsSolved(w, solver.OverrideHint(solver.GetHintID(fcs.Bsb22CommitmentComputePlaceholder), originDiag))
		if (err == nil) != want {
			t.Fatalf("%s: %v", label, err)
		}
		report[label] = map[string]any{"accepted": err == nil, "seconds": time.Since(begin).Seconds(), "encoded_witness_bytes": n}
	}
	solve(&a, true, "actual_witness")
	if os.Getenv("ORIGIN_PROVE") == "1" {
		issueOriginProof(t, cs, &a, scalar, out, report, save)
	}
	orig := a
	bad := orig
	bad.Open.Outputs[0][2] = 19
	bad.Open.Outputs[1][2] = 50
	solve(&bad, false, "stale_effect_surviving_total")
	bd, e := p23Open(bad.Open.words())
	if e != nil {
		t.Fatal(e)
	}
	bad.Effect = bd
	solve(&bad, true, "changed_effect_honest_19_50_opening_only")
	bad = orig
	bad.Open.Outputs[1][2] = 50
	solve(&bad, false, "stale_effect_inert_nonconserving_20_50")
	delegated, e := p23Open(bad.Open.words())
	if e != nil {
		t.Fatal(e)
	}
	bad.Effect = delegated
	solve(&bad, true, "recomputed_effect_inert_nonconserving_20_50")
	report["inert_nonconserving_effect"] = delegated.String()
	bad = orig
	bad.Open.Outputs[1][7] = 123
	solve(&bad, false, "stale_second_output_owner")
	bad = orig
	bad.Proofs[0], bad.Proofs[1] = bad.Proofs[1], bad.Proofs[0]
	solve(&bad, false, "interchanged_parent_proofs")
	bad = orig
	zero := new(g381.Proof)
	zero.Commitments = make([]native381.G1Affine, 1)
	bad.Proofs[1], e = rec.ValueOfProof[bls.G1Affine, bls.G2Affine](zero)
	if e != nil {
		t.Fatal(e)
	}
	solve(&bad, false, "absent_second_proof_zero_points")
	save()
}

func issueOriginProof(t *testing.T, cs constraint.ConstraintSystem, assignment *originCircuit, scalar *big.Int, out string, report map[string]any, save func()) {
	w, err := frontend.NewWitness(assignment, p23Field)
	if err != nil {
		t.Fatal(err)
	}
	pub, err := w.Public()
	if err != nil {
		t.Fatal(err)
	}
	report["setup_kind"] = "disposable native circuit-specific local Groth16 test setup; not Cardano-derived"
	report["proof_stage"] = "setup"
	save()
	t.Log("starting disposable native Groth16 test setup")
	runtime.GC()
	tick := time.Now()
	pk, vk, err := native.Setup(cs)
	if err != nil {
		t.Fatal(err)
	}
	report["setup_seconds"] = time.Since(tick).Seconds()
	report["new_setup"] = true
	report["proof_stage"] = "prove"
	save()
	t.Logf("setup completed in %.3fs; issuing proof", report["setup_seconds"])
	tick = time.Now()
	proof, err := native.Prove(cs, pk, w, rec.GetNativeProverOptions(p23Field, p23Field))
	if err != nil {
		t.Fatal(err)
	}
	report["prove_seconds"] = time.Since(tick).Seconds()
	report["proof_stage"] = "verify"
	save()
	var proofBytes, vkBytes bytes.Buffer
	if _, err := proof.WriteTo(&proofBytes); err != nil {
		t.Fatal(err)
	}
	if _, err := vk.WriteTo(&vkBytes); err != nil {
		t.Fatal(err)
	}
	// Re-read the proof and VK under the exact ordinary receiver ABI.
	pinnedVK := native.NewVerifyingKey(ecc.BLS12_381)
	freshProof := native.NewProof(ecc.BLS12_381)
	if _, err := pinnedVK.ReadFrom(bytes.NewReader(vkBytes.Bytes())); err != nil {
		t.Fatal(err)
	}
	if _, err := freshProof.ReadFrom(bytes.NewReader(proofBytes.Bytes())); err != nil {
		t.Fatal(err)
	}
	tick = time.Now()
	if err := native.Verify(freshProof, pinnedVK, pub, rec.GetNativeVerifierOptions(p23Field, p23Field)); err != nil {
		t.Fatal(err)
	}
	report["verify_seconds"] = time.Since(tick).Seconds()
	wrongPublic, err := frontend.NewWitness(&originCircuit{Effect: new(big.Int).Add(scalar, big.NewInt(1))}, p23Field, frontend.PublicOnly())
	if err != nil {
		t.Fatal(err)
	}
	if err := native.Verify(freshProof, pinnedVK, wrongPublic, rec.GetNativeVerifierOptions(p23Field, p23Field)); err == nil {
		t.Fatal("proof accepted under wrong public statement")
	}
	for name, data := range map[string][]byte{"origin.proof": proofBytes.Bytes(), "origin.vk": vkBytes.Bytes(),
		"origin.public": scalar.FillBytes(make([]byte, 32))} {
		if err := os.WriteFile(filepath.Join(out, name), data, 0600); err != nil {
			t.Fatal(err)
		}
		report[name+"_bytes"] = len(data)
		report[name+"_sha256"] = fmt.Sprintf("%x", sha256.Sum256(data))
	}
	report["proof_stage"] = "verified"
	report["new_proof"] = true
	report["wrong_public_rejected"] = true
	save()
}
