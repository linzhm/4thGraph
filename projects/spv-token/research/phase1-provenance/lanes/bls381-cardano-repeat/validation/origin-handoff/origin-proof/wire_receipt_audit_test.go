package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"math/big"
	"math/bits"
	"os"
	"path/filepath"
	"runtime"
	"syscall"
	"testing"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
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

type wireOriginReceipt struct {
	Wire   p23HandoffWire
	Origin p23Proof
	Key    p23VK `gnark:"-"`
}

func (c *wireOriginReceipt) Define(api frontend.API) error {
	// This independently authenticates signed bytes, both holder signatures,
	// complete ordered outputs, native value bounds and the Forth transition.
	if err := c.Wire.Define(api); err != nil {
		return err
	}
	f := c.Wire.Local.Fields
	effect := bnCommit(api, bnWords(originTag, f[:4], f[4:14], f[14:24], f[36:44], f[46:54]))
	return p23Verify(api, c.Key, c.Origin, effect)
}

func checkAudit(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

func auditRead(t *testing.T, path string) []byte {
	t.Helper()
	b, err := os.ReadFile(path)
	checkAudit(t, err)
	return b
}

func auditWrite(t *testing.T, path string, report map[string]any) {
	t.Helper()
	b, err := json.MarshalIndent(report, "", "  ")
	checkAudit(t, err)
	checkAudit(t, os.WriteFile(path, append(b, '\n'), 0600))
}

func readAuditOrigin(t *testing.T) (*g381.VerifyingKey, native.Proof, p23Proof, p23Proof, p23VK) {
	t.Helper()
	dir, pin := os.Getenv("ORIGIN_SRC"), os.Getenv("ORIGIN_VK_PIN")
	if dir == "" || len(pin) != 64 {
		t.Fatal("expected Origin source and pre-approved VK pin")
	}
	vk := new(g381.VerifyingKey)
	_, err := readAuthObject(filepath.Join(dir, "origin.vk"), vk, pin)
	checkAudit(t, err)
	checkAudit(t, p23CheckReceiptABI(vk))
	proof := native.NewProof(ecc.BLS12_381)
	_, err = readAuthObject(filepath.Join(dir, "origin.proof"), proof, "")
	checkAudit(t, err)
	upstream, err := rec.ValueOfProof[bls.G1Affine, bls.G2Affine](proof)
	checkAudit(t, err)
	key, err := rec.ValueOfVerifyingKeyFixed[bls.G1Affine, bls.G2Affine, bls.GTEl](vk)
	checkAudit(t, err)
	abi, err := frontend.Compile(p23Field, r1cs.NewBuilder, &sizeParent{Secret: make([]frontend.Variable, 1), Public: make([]frontend.Variable, 1)})
	checkAudit(t, err)
	shape := rec.PlaceholderProof[bls.G1Affine, bls.G2Affine](abi)
	return vk, proof, upstream, shape, key
}

func auditSolve(t *testing.T, cs constraint.ConstraintSystem, w frontend.Circuit, label string, want bool) map[string]any {
	t.Helper()
	assignment, err := frontend.NewWitness(w, p23Field)
	checkAudit(t, err)
	start := time.Now()
	err = cs.IsSolved(assignment, solver.OverrideHint(solver.GetHintID(fcs.Bsb22CommitmentComputePlaceholder), originDiag))
	if (err == nil) != want {
		t.Fatalf("%s: %v", label, err)
	}
	return map[string]any{"accepted": err == nil, "seconds": time.Since(start).Seconds()}
}

func wireSelected(words [localWidth]frontend.Variable, i int) (*big.Int, error) {
	return p23Open(bnWords(p23TokenTag, words[:4], words[34+10*i:44+10*i]))
}

func TestOriginOldBoundary(t *testing.T) {
	_, _, proof, placeholder, key := readAuditOrigin(t)
	local, err := handoffRead(os.Getenv("ORIGIN_WIRE_FIXTURE"), "join")
	checkAudit(t, err)
	var a originConsume
	checkAudit(t, json.Unmarshal(auditRead(t, filepath.Join(os.Getenv("ORIGIN_SRC"), "opening.json")), &a.Parent))
	a.Proof = proof
	a.ParentID = [2]frontend.Variable{local.PI[34], local.PI[35]}
	a.Selected = 0
	a.Digest, err = wireSelected(local.PI, 0)
	checkAudit(t, err)
	cs, err := frontend.Compile(p23Field, r1cs.NewBuilder, &originConsume{Proof: placeholder, Key: key})
	checkAudit(t, err)
	report := map[string]any{"scope": "old witness relation without external producer authentication; inert witness records only"}
	report["real_outpoint"] = auditSolve(t, cs, &a, "real outpoint", true)
	a.ParentID = [2]frontend.Variable{0, 0}
	report["inert_id_original_claim"] = auditSolve(t, cs, &a, "inert ID with original claim", false)
	slot := append(a.ParentID[:], a.Parent.Outputs[0][:]...)
	a.Digest, err = p23Open(bnWords(p23TokenTag, a.Parent.Context[:], slot))
	checkAudit(t, err)
	report["inert_id_recomputed_claim"] = auditSolve(t, cs, &a, "inert ID with recomputed claim", true)
	auditWrite(t, filepath.Join(os.Getenv("ORIGIN_AUDIT_OUT"), "old-boundary.json"), report)
}

func TestOriginWireReceipt(t *testing.T) {
	started := time.Now()
	vk, proof, upstream, placeholder, key := readAuditOrigin(t)
	local, err := handoffRead(os.Getenv("ORIGIN_WIRE_FIXTURE"), "join")
	checkAudit(t, err)
	if len(local.Raw) != 494 || len(local.Parents) != 0 {
		t.Fatal("wrong signed fixture")
	}
	shape, err := localShape("join")
	checkAudit(t, err)
	shapeCircuit := wireOriginReceipt{Wire: p23HandoffWire{Local: bnPrivate(shape, nil)}, Origin: placeholder, Key: key}
	f := local.PI
	effect, err := p23Open(bnWords(originTag, f[:4], f[4:14], f[14:24], f[36:44], f[46:54]))
	checkAudit(t, err)
	pub, err := frontend.NewWitness(&originCircuit{Effect: effect}, p23Field, frontend.PublicOnly())
	checkAudit(t, err)
	checkAudit(t, native.Verify(proof, vk, pub, rec.GetNativeVerifierOptions(p23Field, p23Field)))
	start := time.Now()
	cs, err := frontend.Compile(p23Field, r1cs.NewBuilder, &shapeCircuit)
	checkAudit(t, err)
	out := os.Getenv("ORIGIN_AUDIT_OUT")
	report := map[string]any{"scope": "fixed two-token-input signed producer, both holder signatures and Forth rules, recursive Origin, selected finalized outpoint; chain inclusion/unspent external",
		"status": "compiled", "constraints": cs.GetNbConstraints(), "domain_log2": bits.Len(uint(cs.GetNbConstraints() - 1)),
		"compile_s": time.Since(start).Seconds(), "public_scalars": cs.GetNbPublicVariables() - 1,
		"input_vk_sha256": os.Getenv("ORIGIN_VK_PIN"), "cpu_workers": runtime.GOMAXPROCS(0)}
	save := func() {
		var u syscall.Rusage
		checkAudit(t, syscall.Getrusage(syscall.RUSAGE_SELF, &u))
		report["peak_rss_kib"] = u.Maxrss
		report["wall_s"] = time.Since(started).Seconds()
		auditWrite(t, filepath.Join(out, "wire-receipt.json"), report)
	}
	save()
	t.Logf("compiled %d rows", cs.GetNbConstraints())
	makeAssignment := func(i int) wireOriginReceipt {
		digest, err := wireSelected(local.PI, i)
		checkAudit(t, err)
		return wireOriginReceipt{Wire: p23HandoffWire{Local: bnPrivate(local, i), Digest: digest}, Origin: upstream}
	}
	a := makeAssignment(0)
	b := makeAssignment(1)
	report["exact_vout0"] = auditSolve(t, cs, &a, "exact vout 0", true)
	report["exact_vout1"] = auditSolve(t, cs, &b, "exact vout 1", true)
	wrong := a
	wrong.Wire.Local.Selected = 1
	report["wrong_vout"] = auditSolve(t, cs, &wrong, "wrong vout", false)
	wrong = a
	wrong.Wire.Local.Fields[34], wrong.Wire.Local.Fields[35] = 0, 0
	wrong.Wire.Digest, err = wireSelected(wrong.Wire.Local.Fields, 0)
	checkAudit(t, err)
	report["inert_id_recomputed_claim"] = auditSolve(t, cs, &wrong, "inert new ID with recomputed claim", false)
	// Mutate a signature byte in an inert wire buffer, then recompute the full
	// wire ID and both recipient descriptors to isolate authorization enforcement.
	wrong = a
	wrong.Wire.Local.Raw = append([]frontend.Variable(nil), a.Wire.Local.Raw...)
	buf := make([]byte, len(local.Raw))
	for i, x := range local.Raw {
		n, err := frontendVarUint8(x)
		checkAudit(t, err)
		buf[i] = n
	}
	buf[53] ^= 1
	wrong.Wire.Local.Raw[53] = int(buf[53])
	h := sha256.Sum256(buf)
	h = sha256.Sum256(h[:])
	for _, base := range []int{34, 44} {
		for j := range 2 {
			limb := bytes.Clone(h[j*16 : (j+1)*16])
			for x, y := 0, len(limb)-1; x < y; x, y = x+1, y-1 {
				limb[x], limb[y] = limb[y], limb[x]
			}
			wrong.Wire.Local.Fields[base+j] = new(big.Int).SetBytes(limb)
		}
	}
	wrong.Wire.Digest, err = wireSelected(wrong.Wire.Local.Fields, 0)
	checkAudit(t, err)
	report["broken_owner_signature_even_after_rebinding_id"] = auditSolve(t, cs, &wrong, "broken signature and rebound ID", false)
	report["status"] = "solved"
	save()
	if os.Getenv("ORIGIN_WIRE_PROVE") == "1" {
		issueWireReceipts(t, cs, []wireOriginReceipt{a, b}, report, save)
	}
}

func frontendVarUint8(x frontend.Variable) (byte, error) {
	var n uint64
	if _, err := fmt.Sscan(fmt.Sprint(x), &n); err != nil || n > 255 {
		return 0, fmt.Errorf("bad wire byte %v", x)
	}
	return byte(n), nil
}

func issueWireReceipts(t *testing.T, cs constraint.ConstraintSystem, cases []wireOriginReceipt, report map[string]any, save func()) {
	t.Helper()
	out := os.Getenv("ORIGIN_AUDIT_OUT")
	report["status"] = "local_test_setup"
	save()
	t.Log("starting disposable P22/P23 test setup; see measured domain")
	runtime.GC()
	start := time.Now()
	pk, vk, err := native.Setup(cs)
	checkAudit(t, err)
	report["setup_s"] = time.Since(start).Seconds()
	t.Logf("setup completed in %.3fs", report["setup_s"])
	var key bytes.Buffer
	_, err = vk.WriteTo(&key)
	checkAudit(t, err)
	checkAudit(t, os.WriteFile(filepath.Join(out, "receipt.vk"), key.Bytes(), 0600))
	keyPin := fmt.Sprintf("%x", sha256.Sum256(key.Bytes()))
	report["new_vk_sha256"] = keyPin
	report["status"] = "proving"
	save()
	var rows []map[string]any
	for i := range cases {
		w, err := frontend.NewWitness(&cases[i], p23Field)
		checkAudit(t, err)
		start = time.Now()
		proof, err := native.Prove(cs, pk, w, rec.GetNativeProverOptions(p23Field, p23Field))
		checkAudit(t, err)
		row := map[string]any{"selected_vout": i, "prove_s": time.Since(start).Seconds()}
		var buf bytes.Buffer
		_, err = proof.WriteTo(&buf)
		checkAudit(t, err)
		proofPath := filepath.Join(out, fmt.Sprintf("vout%d.proof", i))
		checkAudit(t, os.WriteFile(proofPath, buf.Bytes(), 0600))
		public := cases[i].Wire.Digest.(*big.Int).FillBytes(make([]byte, 32))
		checkAudit(t, os.WriteFile(filepath.Join(out, fmt.Sprintf("vout%d.public", i)), public, 0600))
		row["proof_bytes"] = len(buf.Bytes())
		row["proof_sha256"] = fmt.Sprintf("%x", sha256.Sum256(buf.Bytes()))
		row["public_bytes"] = len(public)
		fresh := native.NewProof(ecc.BLS12_381)
		_, err = readAuthObject(proofPath, fresh, "")
		checkAudit(t, err)
		freshVK := native.NewVerifyingKey(ecc.BLS12_381)
		_, err = readAuthObject(filepath.Join(out, "receipt.vk"), freshVK, keyPin)
		checkAudit(t, err)
		pub, err := frontend.NewWitness(&wireOriginReceipt{Wire: p23HandoffWire{Digest: cases[i].Wire.Digest}}, p23Field, frontend.PublicOnly())
		checkAudit(t, err)
		start = time.Now()
		checkAudit(t, native.Verify(fresh, freshVK, pub, rec.GetNativeVerifierOptions(p23Field, p23Field)))
		row["verify_s"] = time.Since(start).Seconds()
		other, err := frontend.NewWitness(&wireOriginReceipt{Wire: p23HandoffWire{Digest: cases[1-i].Wire.Digest}}, p23Field, frontend.PublicOnly())
		checkAudit(t, err)
		if native.Verify(fresh, freshVK, other, rec.GetNativeVerifierOptions(p23Field, p23Field)) == nil {
			t.Fatal("receipt accepted for the other vout")
		}
		row["other_vout_rejected"] = true
		rows = append(rows, row)
		report["proofs"] = rows
		save()
	}
	report["status"] = "verified"
	save()
}
