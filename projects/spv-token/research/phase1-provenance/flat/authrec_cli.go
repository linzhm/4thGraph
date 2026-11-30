package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"math/big"
	"math/bits"
	"os"
	"path/filepath"
	"runtime"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	fr377 "github.com/consensys/gnark-crypto/ecc/bls12-377/fr"
	fr761 "github.com/consensys/gnark-crypto/ecc/bw6-761/fr"
	native "github.com/consensys/gnark/backend/groth16"
	bwkey "github.com/consensys/gnark/backend/groth16/bw6-761"
	"github.com/consensys/gnark/backend/witness"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	bw "github.com/consensys/gnark/std/algebra/emulated/sw_bw6761"
	bls "github.com/consensys/gnark/std/algebra/native/sw_bls12377"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

var authLocalDir = flag.String("local-dir", "", "directory of signed local proofs, keys and statements")
var authParentDir = flag.String("parent-dir", "", "directory of verified recursive parent receipt")
var authPins = flag.String("input-pins", "", "independent JSON object with mint, merge, next and/or parent VK SHA-256")

func init() { authRecMode = authCommand }

func readAuthObject(path string, dst io.ReaderFrom, pin string) ([]byte, error) {
	b, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	if pin != "" && checksum(b) != pin {
		return nil, fmt.Errorf("VK digest mismatch for %s", path)
	}
	n, err := dst.ReadFrom(bytes.NewReader(b))
	if err != nil {
		return nil, err
	}
	if n != int64(len(b)) {
		return nil, fmt.Errorf("trailing bytes in %s", path)
	}
	return b, nil
}

func authClaim(path, stage string) (authPublic, error) {
	var out authPublic
	b, err := os.ReadFile(path)
	if err != nil {
		return out, err
	}
	var p claim
	d := json.NewDecoder(bytes.NewReader(b))
	d.DisallowUnknownFields()
	if err := d.Decode(&p); err != nil {
		return out, err
	}
	if err := d.Decode(new(any)); err != io.EOF {
		return out, fmt.Errorf("trailing cold claim")
	}
	if p.Stage != stage {
		return out, fmt.Errorf("claim stage %s differs from approved stage %s", p.Stage, stage)
	}
	// An additional 1->2 transfer uses the identical recipient wire schema.
	// It gets a separate history VK with the immediately preceding key fixed.
	codecStage := stage
	if stage == "roll" {
		p.Stage, codecStage = "next", "next"
	}
	if _, err := p.public(codecStage); err != nil {
		return out, err
	}
	// public() validates lengths, ordinary vout bounds and SEC prefix.
	for i, part := range []string{p.Anchor, p.Asset, p.TxID} {
		raw, err := hex.DecodeString(part)
		if err != nil {
			return out, err
		}
		copy(out.PI[2*i:2*i+2], pairOf(raw, i != 1))
	}
	owner, err := hex.DecodeString(p.Owner)
	if err != nil {
		return out, err
	}
	copy(out.PI[6:12], []frontend.Variable{*p.Vout, *p.Satoshis, *p.Amount, *p.Revision, 2, owner[0]})
	copy(out.PI[12:], pairOf(owner[1:], false))
	return out, nil
}

type authBundle struct {
	key   native.VerifyingKey
	proof native.Proof
	pi    []frontend.Variable
}

// Authenticate the imported inner artefact before using it. The outer circuit
// independently performs the same Groth16 verification with a constant VK.
func authImport(curve ecc.ID, dir, vkFile, proofFile, publicFile, pin string) (authBundle, error) {
	var out authBundle
	if len(pin) != 64 {
		return out, fmt.Errorf("missing approved %s pin", vkFile)
	}
	out.key = native.NewVerifyingKey(curve)
	if _, err := readAuthObject(filepath.Join(dir, vkFile), out.key, pin); err != nil {
		return out, err
	}
	out.proof = native.NewProof(curve)
	if _, err := readAuthObject(filepath.Join(dir, proofFile), out.proof, ""); err != nil {
		return out, err
	}
	w, err := witness.New(curve.ScalarField())
	if err != nil {
		return out, err
	}
	if _, err := readAuthObject(filepath.Join(dir, publicFile), w, ""); err != nil {
		return out, err
	}
	switch v := w.Vector().(type) {
	case fr377.Vector:
		for i := range v {
			out.pi = append(out.pi, v[i].BigInt(new(big.Int)))
		}
	case fr761.Vector:
		for i := range v {
			out.pi = append(out.pi, v[i].BigInt(new(big.Int)))
		}
	default:
		return out, fmt.Errorf("unsupported inner field")
	}
	expected := localWidth
	if curve == ecc.BW6_761 {
		expected = 14
	}
	if len(out.pi) != expected {
		return out, fmt.Errorf("statement length %d, expected %d", len(out.pi), expected)
	}
	err = native.Verify(out.proof, out.key, w, rec.GetNativeVerifierOptions(ecc.BW6_761.ScalarField(), curve.ScalarField()))
	return out, err
}

func importLocalAuth(name, keyName string, pins map[string]string) (authLocal, auth377VK, error) {
	var local authLocal
	var key auth377VK
	x, err := authImport(ecc.BLS12_377, *authLocalDir, keyName+".vk", name+".proof", name+".public.wtns", pins[keyName])
	if err != nil {
		return local, key, err
	}
	key, err = rec.ValueOfVerifyingKeyFixed[bls.G1Affine, bls.G2Affine, bls.GT](x.key)
	if err != nil {
		return local, key, err
	}
	local.Proof, err = rec.ValueOfProof[bls.G1Affine, bls.G2Affine](x.proof)
	copy(local.PI[:], x.pi)
	return local, key, err
}

func authShape(a args, pins map[string]string) (frontend.Circuit, error) {
	cold, err := authClaim(a.Claim, a.Stage)
	if err != nil {
		return nil, err
	}
	if a.Stage == "merge" {
		c := &authMerge{Claim: cold}
		c.MintA, c.MintKey, err = importLocalAuth("mint_a", "mint", pins)
		if err != nil {
			return nil, err
		}
		c.MintB, _, err = importLocalAuth("mint_b", "mint", pins)
		if err != nil {
			return nil, err
		}
		c.Merge, c.MergeKey, err = importLocalAuth("merge", "merge", pins)
		return c, err
	}
	if a.Stage != "next" && a.Stage != "roll" {
		return nil, fmt.Errorf("expected merge, next or roll")
	}
	c := &authNext{Claim: cold}
	c.Next, c.NextKey, err = importLocalAuth(a.Stage, "next", pins)
	if err != nil {
		return nil, err
	}
	parent, err := authImport(ecc.BW6_761, *authParentDir, "vk.bin", "proof.bin", "public.wtns", pins["parent"])
	if err != nil {
		return nil, err
	}
	c.ParentKey, err = rec.ValueOfVerifyingKeyFixed[bw.G1Affine, bw.G2Affine, bw.GTEl](parent.key)
	if err != nil {
		return nil, err
	}
	if len(c.ParentKey.CommitmentKeys) == 0 {
		c.PairConstants = authPairKey(parent.key.(*bwkey.VerifyingKey))
	}
	c.ParentProof, err = rec.ValueOfProof[bw.G1Affine, bw.G2Affine](parent.proof)
	copy(c.ParentPI[:], parent.pi)
	return c, err
}

// authVerifyCold has no ancestor input, local proof input, or network dependency.
func authVerifyCold(a args) error {
	c, err := authClaim(a.Claim, a.Stage)
	if err != nil {
		return err
	}
	field := ecc.BW6_761.ScalarField()
	pub, err := frontend.NewWitness(&authMerge{Claim: c}, field, frontend.PublicOnly())
	if err != nil {
		return err
	}
	key := native.NewVerifyingKey(ecc.BW6_761)
	if len(a.Pin) != 64 {
		return fmt.Errorf("expected independent VK SHA256")
	}
	if _, err := readAuthObject(a.VK, key, a.Pin); err != nil {
		return err
	}
	proof := native.NewProof(ecc.BW6_761)
	if _, err := readAuthObject(a.Proof, proof, ""); err != nil {
		return err
	}
	start := time.Now()
	if err := native.Verify(proof, key, pub, rec.GetNativeVerifierOptions(field, field)); err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(map[string]any{"accepted": true, "stage": a.Stage, "public_elements": 14,
		"history": "authorized bounded ancestry", "chain_inclusion": "unverified", "unspent": "unknown", "verify_s": time.Since(start).Seconds()})
}

func authCommand(a args) error {
	if a.Mode == "authrec-verify" {
		return authVerifyCold(a)
	}
	if a.Mode != "authrec-size" && a.Mode != "authrec-prove" {
		return fmt.Errorf("unknown authrec mode")
	}
	b, err := os.ReadFile(*authPins)
	if err != nil {
		return err
	}
	var pins map[string]string
	if err = json.Unmarshal(b, &pins); err != nil {
		return err
	}
	shape, err := authShape(a, pins)
	if err != nil {
		return err
	}
	field := ecc.BW6_761.ScalarField()
	// Snapshot the witness first: gnark rewrites assigned slice elements while compiling.
	w, err := frontend.NewWitness(shape, field)
	if err != nil {
		return err
	}
	pub, err := w.Public()
	if err != nil {
		return err
	}
	if err = os.MkdirAll(a.Out, 0755); err != nil {
		return err
	}
	return authBuild(a, shape, w, pub, pins)
}

func authBuild(a args, shape frontend.Circuit, w, pub witness.Witness, pins map[string]string) error {
	field := ecc.BW6_761.ScalarField()
	start := time.Now()
	cs, err := frontend.Compile(field, r1cs.NewBuilder, shape)
	if err != nil {
		return err
	}
	rows := cs.GetNbConstraints()
	domain := 1 << bits.Len(uint(rows-1))
	report := map[string]any{"rows": rows, "domain": domain, "curve": "BW6-761", "stage": a.Stage, "public_elements": cs.GetNbPublicVariables() - 1,
		"compile_s": time.Since(start).Seconds(), "input_vk_sha256": pins, "peak_rss_kib": rssKiB(), "GOMAXPROCS": runtime.GOMAXPROCS(0)}
	digest := sha256.New()
	n, err := cs.WriteTo(digest)
	if err != nil {
		return err
	}
	report["r1cs_bytes"], report["r1cs_sha256"] = n, fmt.Sprintf("%x", digest.Sum(nil))
	report["commitment_keys"] = len(cs.GetCommitments().CommitmentIndexes())
	save := func() error { return writeJSON(filepath.Join(a.Out, "results.json"), report) }
	if err = save(); err != nil {
		return err
	}
	fmt.Fprintf(os.Stderr, "authenticated recursion %s: %d rows, domain %d\n", a.Stage, rows, domain)
	if a.Mode == "authrec-size" {
		return nil
	}
	if domain > 1<<22 {
		return fmt.Errorf("authenticated recursive circuit exceeds 2^22: %d", domain)
	}
	if err = cs.IsSolved(w); err != nil {
		return err
	}
	report["positive_witness_solved"] = true
	if err = save(); err != nil {
		return err
	}
	start = time.Now()
	pk, vk, err := native.Setup(cs)
	if err != nil {
		return err
	}
	report["local_test_setup_s"] = time.Since(start).Seconds()
	if err = save(); err != nil {
		return err
	}
	start = time.Now()
	p, err := native.Prove(cs, pk, w, rec.GetNativeProverOptions(field, field))
	if err != nil {
		return err
	}
	report["prove_s"] = time.Since(start).Seconds()
	start = time.Now()
	if err = native.Verify(p, vk, pub, rec.GetNativeVerifierOptions(field, field)); err != nil {
		return err
	}
	report["verify_s"] = time.Since(start).Seconds()
	for name, obj := range map[string]io.WriterTo{"proof.bin": p, "vk.bin": vk, "public.wtns": pub} {
		data, err := bytesOf(obj)
		if err != nil {
			return err
		}
		if err = os.WriteFile(filepath.Join(a.Out, name), data, 0644); err != nil {
			return err
		}
		report[name+"_bytes"], report[name+"_sha256"] = len(data), checksum(data)
	}
	data, err := bytesOf(w)
	if err != nil {
		return err
	}
	report["prover_witness_bytes"] = len(data)
	report["peak_rss_kib"] = rssKiB()
	return save()
}
