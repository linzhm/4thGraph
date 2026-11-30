package main

import (
	"crypto/sha256"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"math/bits"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	native "github.com/consensys/gnark/backend/groth16"
	gBN "github.com/consensys/gnark/backend/groth16/bn254"
	"github.com/consensys/gnark/backend/witness"
	"github.com/consensys/gnark/constraint"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

var bnParentPin = flag.String("bn-parent-pin", "", "approved predecessor VK SHA-256")
var bnCache = flag.String("bn-cache", filepath.Join(os.TempDir(), "provenance-bn-keys"), "local temporary proving-key directory")

func init() { bnRollMode = bnCommand }

var bnField = ecc.BN254.ScalarField()

func bnPred(stage string) string {
	return map[string]string{"pair": "mint", "merge": "pair", "next": "merge", "roll": "next"}[stage]
}

// Native verification of an already serialized parent using exactly the
// recursion transcript. The circuit independently checks the expected digest.
func bnImport(dir, name string, key native.VerifyingKey) (native.Proof, error) {
	p := native.NewProof(ecc.BN254)
	if _, e := readAuthObject(filepath.Join(dir, name+".proof"), p, ""); e != nil {
		return nil, e
	}
	w, e := witness.New(bnField)
	if e != nil {
		return nil, e
	}
	if _, e = readAuthObject(filepath.Join(dir, name+".public"), w, ""); e != nil {
		return nil, e
	}
	return p, native.Verify(p, key, w, rec.GetNativeVerifierOptions(bnField, bnField))
}

func bnCold(a args) error {
	// The terminal transfer descriptor may be opened under the next-hop grammar
	// for subsequent levels. The caller pins the specific deployed circuit key.
	if a.Stage != "merge" && a.Stage != "next" && a.Stage != "roll" {
		return fmt.Errorf("cold receipt expects merge, next or roll")
	}
	desc, e := authClaim(a.Claim, a.Stage)
	if e != nil {
		return e
	}
	if len(a.Pin) != 64 {
		return fmt.Errorf("approved terminal VK SHA-256 required")
	}
	vk := native.NewVerifyingKey(ecc.BN254)
	if _, e = readAuthObject(a.VK, vk, a.Pin); e != nil {
		return e
	}
	var public frontend.Circuit
	if a.Mode == "bn-repeat-verify" {
		if a.Stage == "merge" {
			return fmt.Errorf("repeat verifier expects a transfer receipt")
		}
		dig, err := bnRepeatReceiveDigest(desc.PI, vk)
		if err != nil {
			return err
		}
		public = &bnRepeat{Digest: dig}
	} else {
		dig, err := bnReceiveDigest(a.Stage, desc.PI, 0)
		if err != nil {
			return err
		}
		public = &bnCircuit{Digest: dig}
	}
	w, e := frontend.NewWitness(public, bnField, frontend.PublicOnly())
	if e != nil {
		return e
	}
	proof := native.NewProof(ecc.BN254)
	if _, e = readAuthObject(a.Proof, proof, ""); e != nil {
		return e
	}
	t := time.Now()
	if e = native.Verify(proof, vk, w, rec.GetNativeVerifierOptions(bnField, bnField)); e != nil {
		return e
	}
	return json.NewEncoder(os.Stdout).Encode(map[string]any{"accepted": true, "stage": a.Stage, "verify_s": time.Since(t).Seconds()})
}

func bnSource(stage, dir string) (constraint.ConstraintSystem, native.VerifyingKey, error) {
	if stage == "mint" {
		return nil, nil, nil
	}
	pred := bnPred(stage)
	if pred == "" {
		return nil, nil, fmt.Errorf("unknown stage %q", stage)
	}
	// The parent's constraint system is used only to allocate the single proof
	// commitment and single public digest. The actual pinned VK authenticates the
	// full relation. Explicitly compare its commitment count and public arity.
	cc, err := frontend.Compile(bnField, r1cs.NewBuilder, &sizeParent{Secret: make([]frontend.Variable, 1), Public: make([]frontend.Variable, 1)})
	if err != nil {
		return nil, nil, err
	}
	if dir == "" {
		_, k, e := native.Setup(cc)
		return cc, k, e
	}
	if len(*bnParentPin) != 64 {
		return nil, nil, fmt.Errorf("approved predecessor VK pin required")
	}
	k := native.NewVerifyingKey(ecc.BN254)
	if _, e := readAuthObject(filepath.Join(dir, pred+".vk"), k, *bnParentPin); e != nil {
		return nil, nil, e
	}
	vk := k.(*gBN.VerifyingKey)
	if len(vk.CommitmentKeys) != 1 || len(vk.G1.K) != 3 {
		return nil, nil, fmt.Errorf("expected actual VK with one public scalar and one commitment")
	}
	return cc, k, nil
}

func bnLoadAssignment(a args, name string, vk native.VerifyingKey) (*bnCircuit, error) {
	var ctx [4]frontend.Variable
	var slots [2][10]frontend.Variable
	var local *LocalCircuit
	var err error
	switch a.Stage {
	case "pair":
		cp, e := readLocalClaim(filepath.Join(a.Claim, "merge.claim.json"))
		if e != nil {
			return nil, e
		}
		tmp, e := localShape("merge")
		if e != nil {
			return nil, e
		}
		if e = cp.fill(tmp); e != nil {
			return nil, e
		}
		copy(ctx[:], tmp.PI[:4])
		copy(slots[0][:], tmp.PI[4:14])
		copy(slots[1][:], tmp.PI[14:24])
	default:
		cp, e := readLocalClaim(filepath.Join(a.Claim, name+".claim.json"))
		if e != nil {
			return nil, e
		}
		packet := a.Fixture
		if st, statErr := os.Stat(packet); statErr == nil && st.IsDir() {
			packet = filepath.Join(packet, name+"-only.json")
		}
		local, err = loadLocal(packet, name, cp)
		if err != nil {
			return nil, err
		}
	}
	names := map[string][]string{"pair": {"mint_a", "mint_b"}, "merge": {"pair"}, "next": {"merge"}, "roll": {"next"}}[a.Stage]
	parents := make([]native.Proof, 0, len(names))
	for _, p := range names {
		proof, e := bnImport(*authParentDir, p, vk)
		if e != nil {
			return nil, e
		}
		parents = append(parents, proof)
	}
	selected := a.Vout
	if a.Stage == "mint" || a.Stage == "pair" {
		selected = 0
	}
	return newBNAssignment(a.Stage, selected, local, ctx, slots, parents)
}

func saveBNObject(path string, obj io.WriterTo) (int64, error) {
	f, e := os.CreateTemp(filepath.Dir(path), ".bn-artifact-")
	if e != nil {
		return 0, e
	}
	defer os.Remove(f.Name())
	n, e := obj.WriteTo(f)
	closeErr := f.Close()
	if e != nil {
		return 0, e
	}
	if closeErr != nil {
		return 0, closeErr
	}
	return n, os.Rename(f.Name(), path)
}

// Reopen an approved, stage-specific PK without redoing setup. The run report
// binds the local cache entry to the stage, its predecessor VK and row count.
// Native verification with the pinned VK is repeated after every proof.
func bnKeys(a args, cc constraint.ConstraintSystem, report map[string]any) (native.ProvingKey, native.VerifyingKey, error) {
	h := sha256.New()
	encoded, err := cc.WriteTo(h)
	if err != nil {
		return nil, nil, err
	}
	csHash := fmt.Sprintf("%x", h.Sum(nil))
	report["r1cs_sha256"], report["r1cs_bytes"], report["cpu_workers"] = csHash, encoded, runtime.GOMAXPROCS(0)
	var pk native.ProvingKey
	var vk native.VerifyingKey
	dst := filepath.Join(a.Out, a.Stage+".vk")
	keyPath := a.VK
	if _, err := os.Stat(dst); err == nil && keyPath == "" {
		keyPath = dst
	} else if err != nil && !os.IsNotExist(err) {
		return nil, nil, err
	}
	if keyPath != "" {
		var prior struct {
			R1CS   string `json:"r1cs_sha256"`
			Stage  string `json:"stage"`
			Pin    string `json:"vk_sha256"`
			Parent string `json:"parent_vk_sha256"`
			Rows   int    `json:"constraints"`
		}
		b, err := os.ReadFile(filepath.Join(filepath.Dir(keyPath), a.Stage+".json"))
		if err != nil {
			return nil, nil, err
		}
		if err = json.Unmarshal(b, &prior); err != nil {
			return nil, nil, err
		}
		if (prior.R1CS != "" && prior.R1CS != csHash) || len(prior.Pin) != 64 || prior.Stage != a.Stage || prior.Parent != *bnParentPin || prior.Rows != cc.GetNbConstraints() {
			return nil, nil, fmt.Errorf("cached key metadata differs from requested circuit")
		}
		if a.VK != "" && a.Pin != prior.Pin {
			return nil, nil, fmt.Errorf("supplied key requires its approved stage VK pin")
		}
		if a.Pin != "" && a.Pin != prior.Pin {
			return nil, nil, fmt.Errorf("unexpected cache VK pin")
		}
		vk = native.NewVerifyingKey(ecc.BN254)
		if _, err = readAuthObject(keyPath, vk, prior.Pin); err != nil {
			return nil, nil, err
		}
		f, err := os.Open(filepath.Join(*bnCache, a.Stage+"-"+prior.Pin+".pk"))
		if err != nil {
			return nil, nil, err
		}
		defer f.Close()
		st, err := f.Stat()
		if err != nil {
			return nil, nil, err
		}
		pk = native.NewProvingKey(ecc.BN254)
		started := time.Now()
		n, err := pk.ReadFrom(f)
		report["pk_read_s"] = time.Since(started).Seconds()
		report["pk_read_bytes"] = n
		if err != nil {
			return nil, nil, err
		}
		if st.Size() != n {
			return nil, nil, fmt.Errorf("trailing PK bytes")
		}
		report["reused_key"] = true
	} else {
		if a.Pin != "" {
			return nil, nil, fmt.Errorf("cannot create setup for predeclared VK pin")
		}
		t := time.Now()
		var err error
		pk, vk, err = native.Setup(cc)
		if err != nil {
			return nil, nil, err
		}
		report["setup_s"] = time.Since(t).Seconds()
		report["reused_key"] = false
	}
	raw, err := bytesOf(vk)
	if err != nil {
		return nil, nil, err
	}
	pin := checksum(raw)
	if old, err := os.ReadFile(dst); err == nil && checksum(old) != pin {
		return nil, nil, fmt.Errorf("refusing to replace a different stage VK")
	}
	if keyPath == "" {
		if _, err = saveBNObject(filepath.Join(*bnCache, a.Stage+"-"+pin+".pk"), pk); err != nil {
			return nil, nil, err
		}
	}
	report["vk_sha256"], report["vk_bytes"] = pin, len(raw)
	if info, e := os.Stat(filepath.Join(*bnCache, a.Stage+"-"+pin+".pk")); e == nil {
		report["cached_pk_bytes"] = info.Size()
	}
	if err = os.WriteFile(dst, raw, 0644); err != nil {
		return nil, nil, err
	}
	return pk, vk, nil
}

func bnCommand(a args) error {
	if a.Mode == "bn-verify" || a.Mode == "bn-repeat-verify" {
		return bnCold(a)
	}
	if strings.HasPrefix(a.Mode, "bn-repeat-") {
		return runBNRepeat(a)
	}
	if a.Mode != "bn-size" && a.Mode != "bn-prove" {
		return fmt.Errorf("unknown BN operation")
	}
	pred := bnPred(a.Stage)
	dir := *authParentDir
	if a.Mode == "bn-prove" && a.Stage != "mint" && dir == "" {
		return fmt.Errorf("pinned genuine predecessor directory required")
	}
	cs, vk, e := bnSource(a.Stage, dir)
	if e != nil {
		return e
	}
	shape, e := newBNShape(a.Stage, cs, vk)
	if e != nil {
		return e
	}
	t := time.Now()
	cc, e := frontend.Compile(bnField, r1cs.NewBuilder, shape)
	if e != nil {
		return e
	}
	rows := cc.GetNbConstraints()
	power := bits.Len(uint(rows - 1))
	report := map[string]any{"stage": a.Stage, "curve": "BN254", "mode": a.Mode, "constraints": rows, "domain_log2": power, "public_inputs": cc.GetNbPublicVariables() - 1, "commitments": len(cc.GetCommitments().CommitmentIndexes()), "compile_s": time.Since(t).Seconds(), "representative_parent_vk": pred != "" && dir == "", "parent_vk_sha256": *bnParentPin}
	if e = os.MkdirAll(a.Out, 0755); e != nil {
		return e
	}
	reportName := a.Stage + ".json"
	if a.Mode == "bn-size" {
		reportName = a.Stage + ".size.json"
	}
	record := func() error { return writeJSON(filepath.Join(a.Out, reportName), report) }
	if a.Mode == "bn-size" {
		if err := record(); err != nil {
			return err
		}
		return json.NewEncoder(os.Stdout).Encode(report)
	}
	if power > 22 {
		return fmt.Errorf("2^%d required, exceeds 2^22", power)
	}
	if err := os.MkdirAll(*bnCache, 0700); err != nil {
		return err
	}
	if _, err := os.Stat(filepath.Join(a.Out, a.Stage+".vk")); os.IsNotExist(err) && a.VK == "" {
		if err := record(); err != nil {
			return err
		}
	}
	pk, actual, e := bnKeys(a, cc, report)
	if e != nil {
		return e
	}
	if e = record(); e != nil {
		return e
	}
	names := []string{a.Stage}
	if a.Stage == "mint" {
		names = []string{"mint_a", "mint_b"}
	}
	results := map[string]any{}
	for _, name := range names {
		assign, e := bnLoadAssignment(a, name, vk)
		if e != nil {
			return e
		}
		result, err := bnEmit(a.Out, name, cc, assign, pk, actual)
		if err != nil {
			return err
		}
		result["digest"] = fmt.Sprint(assign.Digest)
		if len(assign.Local) == 1 {
			result["current_raw_bytes"] = len(assign.Local[0].Raw)
			result["current_signature_script_bytes"] = 73 * len(assign.Local[0].OwnerY)
			anchorN := 0
			for _, r := range assign.Local[0].Anchor {
				anchorN += len(r)
			}
			result["anchor_raw_bytes"] = anchorN
		} else {
			result["current_raw_bytes"] = 0
			result["current_signature_script_bytes"] = 0
		}
		pn, _ := bnParents(a.Stage)
		result["parent_proofs"] = pn
		result["cpu_workers"] = runtime.GOMAXPROCS(0)
		results[name] = result
		report["proofs"] = results
		if e = record(); e != nil {
			return e
		}
	}
	return json.NewEncoder(os.Stdout).Encode(report)
}

func bnEmit(dir, name string, cc constraint.ConstraintSystem, assignment frontend.Circuit, pk native.ProvingKey, vk native.VerifyingKey) (map[string]any, error) {
	w, e := frontend.NewWitness(assignment, bnField)
	if e != nil {
		return nil, e
	}
	pub, e := w.Public()
	if e != nil {
		return nil, e
	}
	t := time.Now()
	proof, e := native.Prove(cc, pk, w, rec.GetNativeProverOptions(bnField, bnField))
	if e != nil {
		return nil, e
	}
	tProof := time.Since(t).Seconds()
	t = time.Now()
	if e = native.Verify(proof, vk, pub, rec.GetNativeVerifierOptions(bnField, bnField)); e != nil {
		return nil, e
	}
	tVerify := time.Since(t).Seconds()
	proofN, e := saveBNObject(filepath.Join(dir, name+".proof"), proof)
	if e != nil {
		return nil, e
	}
	pubN, e := saveBNObject(filepath.Join(dir, name+".public"), pub)
	if e != nil {
		return nil, e
	}
	witN, e := w.WriteTo(io.Discard)
	if e != nil {
		return nil, e
	}
	return map[string]any{"prove_s": tProof, "verify_s": tVerify, "proof_bytes": proofN, "public_bytes": pubN, "witness_bytes": witN}, nil
}

var bnPriorReceipt = flag.String("bn-prior-receipt", "", "previous repeat receipt prefix (path without .proof/.public); omit on entry from the approved merge")

var bnFollowRoll = flag.Bool("bn-follow-roll", false, "after issuing next:0 re-read its detached proof and issue roll under the same in-memory PK; -fixture is the packet directory")
var bnOtherNext = flag.Bool("bn-other-next", false, "issue next:1 separately under the same parameters after next:0 and roll")
var bnRollVout = flag.Int("bn-roll-vout", 0, "selected roll output when -bn-follow-roll is used")

func runBNRepeat(a args) error {
	if a.Mode != "bn-repeat-size" && a.Mode != "bn-repeat-prove" {
		return fmt.Errorf("unsupported BN repeat operation")
	}
	if a.Stage != "next" && a.Stage != "roll" {
		return fmt.Errorf("repeat expects next or roll")
	}
	if a.Mode == "bn-repeat-prove" && *authParentDir == "" {
		return fmt.Errorf("actual pinned merge VK required")
	}
	predecessor, mergeVK, e := bnSource("next", *authParentDir)
	if e != nil {
		return e
	}
	shape, e := newBNRepeatShape(predecessor, mergeVK)
	if e != nil {
		return e
	}
	start := time.Now()
	cc, e := frontend.Compile(bnField, r1cs.NewBuilder, shape)
	if e != nil {
		return e
	}
	rows := cc.GetNbConstraints()
	power := bits.Len(uint(rows - 1))
	report := map[string]any{"stage": "repeat", "event": a.Stage, "mode": a.Mode, "curve": "BN254", "constraints": rows, "domain_log2": power, "compile_s": time.Since(start).Seconds(), "public_inputs": cc.GetNbPublicVariables() - 1, "commitments": len(cc.GetCommitments().CommitmentIndexes()), "representative_parent_vk": *authParentDir == "", "parent_vk_sha256": *bnParentPin}
	if e = os.MkdirAll(a.Out, 0755); e != nil {
		return e
	}
	if a.Mode == "bn-repeat-size" {
		if e = writeJSON(filepath.Join(a.Out, "repeat.size.json"), report); e != nil {
			return e
		}
		return json.NewEncoder(os.Stdout).Encode(report)
	}
	if power > 22 {
		return fmt.Errorf("repeat requires 2^%d, exceeds 2^22", power)
	}
	recurrent := *bnPriorReceipt != ""
	if a.Stage == "roll" && !recurrent {
		return fmt.Errorf("roll requires the preceding repeat receipt")
	}
	if recurrent && a.VK == "" {
		if _, e = os.Stat(filepath.Join(a.Out, "repeat.vk")); e != nil {
			return fmt.Errorf("recurrent step requires the approved existing repeat VK and PK")
		}
	}
	signing := a
	signing.Stage = "repeat"
	if e = os.MkdirAll(*bnCache, 0700); e != nil {
		return e
	}
	pk, self, e := bnKeys(signing, cc, report)
	if e != nil {
		return e
	}
	if report["reused_key"] == false {
		if e = writeJSON(filepath.Join(a.Out, "repeat.json"), report); e != nil {
			return e
		}
	} else {
		if _, e = os.Stat(filepath.Join(a.Out, "repeat.json")); os.IsNotExist(e) {
			if e = writeJSON(filepath.Join(a.Out, "repeat.json"), report); e != nil {
				return e
			}
		}
	}
	sourceDir, sourceName, sourceVK := *authParentDir, "merge", mergeVK
	if recurrent {
		sourceDir, sourceName, sourceVK = filepath.Dir(*bnPriorReceipt), filepath.Base(*bnPriorReceipt), self
	}
	type step struct {
		event                 string
		vout                  int
		destination           string
		parentDir, parentName string
		parentKey             native.VerifyingKey
		recurrent             bool
	}
	steps := []step{{a.Stage, a.Vout, a.Out, sourceDir, sourceName, sourceVK, recurrent}}
	if *bnFollowRoll {
		if a.Stage != "next" || a.Vout != 0 || recurrent {
			return fmt.Errorf("follow-roll starts with next:0 from approved merge")
		}
		steps = append(steps, step{"roll", *bnRollVout, a.Out, a.Out, "next", self, true})
	}
	if *bnOtherNext {
		if !*bnFollowRoll {
			return fmt.Errorf("other-next requires next:0 and follow-roll")
		}
		steps = append(steps, step{"next", 1, filepath.Join(a.Out, "next-1"), sourceDir, sourceName, sourceVK, false})
	}
	for _, issue := range steps {
		event, vout := issue.event, issue.vout
		if err := os.MkdirAll(issue.destination, 0755); err != nil {
			return err
		}
		proof, err := bnImport(issue.parentDir, issue.parentName, issue.parentKey)
		if err != nil {
			return err
		}
		cp, err := readLocalClaim(filepath.Join(a.Claim, event+".claim.json"))
		if err != nil {
			return err
		}
		packet := a.Fixture
		if info, err := os.Stat(packet); err == nil && info.IsDir() {
			packet = filepath.Join(packet, event+"-only.json")
		}
		local, err := loadLocal(packet, event, cp)
		if err != nil {
			return err
		}
		if vout < 0 || vout >= len(local.OutputY) {
			return fmt.Errorf("target absent")
		}
		assign, err := newBNRepeatAssignment(local, vout, issue.recurrent, self, issue.parentKey, proof)
		if err != nil {
			return err
		}
		result, err := bnEmit(issue.destination, event, cc, assign, pk, self)
		if err != nil {
			return err
		}
		result["digest"] = fmt.Sprint(assign.Digest)
		result["current_raw_bytes"] = len(local.Raw)
		result["current_signature_script_bytes"] = 73 * len(local.OwnerY)
		result["ancestor_raw_bytes"] = 0
		result["parent_proofs"] = 1
		result["cpu_workers"] = runtime.GOMAXPROCS(0)
		report["event"] = event
		report["recurrent"] = issue.recurrent
		report["selected_vout"] = vout
		report["proofs"] = map[string]any{event: result}
		if e = writeJSON(filepath.Join(issue.destination, event+".repeat.json"), report); e != nil {
			return e
		}
		if e = json.NewEncoder(os.Stdout).Encode(report); e != nil {
			return e
		}
	}
	return nil
}
