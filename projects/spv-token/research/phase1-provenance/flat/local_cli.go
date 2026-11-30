package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"math/bits"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark-crypto/ecc/bls12-377/fr"
	g377 "github.com/consensys/gnark/backend/groth16/bls12-377"
	r377 "github.com/consensys/gnark/constraint/bls12-377"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	recgroth "github.com/consensys/gnark/std/recursion/groth16"
)

func init() { localMode = localCommand }

func verifyLocal(a args) error {
	p, err := readLocalClaim(a.Claim)
	if err != nil {
		return err
	}
	c, err := localShape(a.Stage)
	if err != nil {
		return err
	}
	if err = p.fill(c); err != nil {
		return err
	}
	field := ecc.BLS12_377.ScalarField()
	public, err := frontend.NewWitness(c, field, frontend.PublicOnly())
	if err != nil {
		return err
	}
	v, err := os.ReadFile(a.VK)
	if err != nil {
		return err
	}
	if checksum(v) != a.Pin {
		return fmt.Errorf("unapproved local VK")
	}
	var vk g377.VerifyingKey
	n, err := vk.ReadFrom(bytes.NewReader(v))
	if err != nil || n != int64(len(v)) {
		return fmt.Errorf("malformed VK: %v", err)
	}
	pb, err := os.ReadFile(a.Proof)
	if err != nil {
		return err
	}
	var proof g377.Proof
	n, err = proof.ReadFrom(bytes.NewReader(pb))
	if err != nil || n != int64(len(pb)) {
		return fmt.Errorf("malformed proof: %v", err)
	}
	start := time.Now()
	if err = g377.Verify(&proof, &vk, public.Vector().(fr.Vector), recgroth.GetNativeVerifierOptions(ecc.BW6_761.ScalarField(), field)); err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(map[string]any{"stage": p.Stage, "accepted": true, "verify_s": time.Since(start).Seconds(), "history": "direct parents require admitted receipts", "chain_inclusion": "unknown", "current_unspent": "unknown"})
}

func localCommand(a args) error {
	if a.Mode == "local-verify" {
		return verifyLocal(a)
	}
	if a.Mode != "local-fingerprint" && a.Mode != "local-size" && a.Mode != "local-prove" && a.Mode != "local-issue" {
		return fmt.Errorf("unknown local mode")
	}
	if a.Stage != "mint" && a.Stage != "merge" && a.Stage != "next" {
		return fmt.Errorf("unknown local stage")
	}
	shape, err := localShape(a.Stage)
	if err != nil {
		return err
	}
	if err = os.MkdirAll(a.Out, 0755); err != nil {
		return err
	}
	start := time.Now()
	field := ecc.BLS12_377.ScalarField()
	cs, err := frontend.Compile(field, r1cs.NewBuilder, shape)
	if err != nil {
		return err
	}
	r := cs.(*r377.R1CS)
	rows := r.GetNbConstraints()
	domain := 1 << bits.Len(uint(rows-1))
	report := map[string]any{"stage": a.Stage, "rows": rows, "domain": domain, "compile_s": time.Since(start).Seconds(), "peak_rss_kib": rssKiB(), "public_elements": r.GetNbPublicVariables() - 1, "go": runtime.Version(), "GOMAXPROCS": runtime.GOMAXPROCS(0)}
	if a.Mode == "local-fingerprint" {
		digest := sha256.New()
		n, err := r.WriteTo(digest)
		if err != nil {
			return err
		}
		return json.NewEncoder(os.Stdout).Encode(map[string]any{"stage": a.Stage, "r1cs_sha256": fmt.Sprintf("%x", digest.Sum(nil)), "r1cs_bytes": n, "domain": domain, "rows": rows, "public_elements": r.GetNbPublicVariables() - 1})
	}
	reportName := a.Stage
	if a.Mode == "local-issue" {
		reportName = strings.TrimSuffix(filepath.Base(a.Claim), ".claim.json") + ".issue"
	}
	save := func() error { return writeJSON(filepath.Join(a.Out, reportName+".local.json"), report) }
	if err = save(); err != nil {
		return err
	}
	fmt.Fprintf(os.Stderr, "%s local: %d R1CS rows, domain %d\n", a.Stage, rows, domain)
	if a.Mode == "local-size" {
		return nil
	}
	if domain > 1<<22 {
		return fmt.Errorf("2^22 domain exceeded")
	}
	names := []string{a.Stage}
	if a.Stage == "mint" {
		names = []string{"mint_a", "mint_b"}
	}
	var vk g377.VerifyingKey
	var pk g377.ProvingKey
	runtime.GC()
	if a.Mode == "local-issue" {
		start = time.Now()
		if a.Pin == "" {
			return fmt.Errorf("existing setup requires an approved -vk-sha256")
		}
		vb, err := os.ReadFile(filepath.Join(a.Out, a.Stage+".vk"))
		if err != nil {
			return err
		}
		if checksum(vb) != a.Pin {
			return fmt.Errorf("unexpected existing setup verification key")
		}
		n, err := vk.ReadFrom(bytes.NewReader(vb))
		if err != nil || n != int64(len(vb)) {
			return fmt.Errorf("invalid local verification key: %v", err)
		}
		pkf, err := os.Open(filepath.Join(a.Out, a.Stage+".pk"))
		if err != nil {
			return err
		}
		pkBytes, err := pk.ReadFrom(pkf)
		if err != nil {
			pkf.Close()
			return err
		}
		extra := make([]byte, 1)
		_, e := pkf.Read(extra)
		pkf.Close()
		if e != io.EOF {
			return fmt.Errorf("trailing local proving key bytes")
		}
		names = []string{strings.TrimSuffix(filepath.Base(a.Claim), ".claim.json")}
		report["reused_vk_sha256"] = a.Pin
		report["pk_read_s"], report["pk_bytes"] = time.Since(start).Seconds(), pkBytes
	} else {
		start = time.Now()
		if err = g377.Setup(r, &pk, &vk); err != nil {
			return err
		}
		report["setup_s"] = time.Since(start).Seconds()
		vb, err := bytesOf(&vk)
		if err != nil {
			return err
		}
		report["vk_bytes"], report["vk_sha256"], report["commitment_keys"] = len(vb), checksum(vb), len(pk.CommitmentKeys)
		if err = os.WriteFile(filepath.Join(a.Out, a.Stage+".vk"), vb, 0644); err != nil {
			return err
		}
		// Persist only local test parameters. Stream to avoid copying the large PK in memory.
		pkf, err := os.Create(filepath.Join(a.Out, a.Stage+".pk"))
		if err != nil {
			return err
		}
		count, err := pk.WriteTo(pkf)
		closeErr := pkf.Close()
		if err != nil {
			return err
		}
		if closeErr != nil {
			return closeErr
		}
		report["pk_bytes"] = count
	}
	report["peak_rss_kib"] = rssKiB()
	if err = save(); err != nil {
		return err
	}
	for _, name := range names {
		path := filepath.Join(a.Claim, name+".claim.json")
		if a.Mode == "local-issue" {
			path = a.Claim
		}
		claim, err := readLocalClaim(path)
		if err != nil {
			return err
		}
		c, err := loadLocal(a.Fixture, name, claim)
		if err != nil {
			return err
		}
		w, err := frontend.NewWitness(c, field)
		if err != nil {
			return err
		}
		pub, err := w.Public()
		if err != nil {
			return err
		}
		pw, err := bytesOf(pub)
		if err != nil {
			return err
		}
		wb, err := bytesOf(w)
		if err != nil {
			return err
		}
		start = time.Now()
		proof, err := g377.Prove(r, &pk, w, recgroth.GetNativeProverOptions(ecc.BW6_761.ScalarField(), field))
		if err != nil {
			return err
		}
		proverS := time.Since(start).Seconds()
		start = time.Now()
		if err = g377.Verify(proof, &vk, pub.Vector().(fr.Vector), recgroth.GetNativeVerifierOptions(ecc.BW6_761.ScalarField(), field)); err != nil {
			return err
		}
		verifyS := time.Since(start).Seconds()
		pb, err := bytesOf(proof)
		if err != nil {
			return err
		}
		for ext, data := range map[string][]byte{".proof": pb, ".public.wtns": pw} {
			if err = os.WriteFile(filepath.Join(a.Out, name+ext), data, 0644); err != nil {
				return err
			}
		}
		report[name] = map[string]any{"witness_bytes": len(wb), "public_witness_bytes": len(pw), "prove_s": proverS, "verify_s": verifyS, "proof_bytes": len(pb), "proof_sha256": checksum(pb)}
		report["peak_rss_kib"] = rssKiB()
		if err = save(); err != nil {
			return err
		}
	}
	return nil
}
