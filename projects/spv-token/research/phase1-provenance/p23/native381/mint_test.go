package main

import (
	"fmt"
	"math/big"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	h381 "github.com/consensys/gnark-crypto/ecc/bls12-381/fr/mimc"
	native "github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

const p23MintTag = "4GL1/regtest/BLS381/mint/v1"
const p23TokenTag = "4GL1/regtest/BLS381/token/v1"

var p23Field = ecc.BLS12_381.ScalarField()

func p23Open(words []frontend.Variable) (*big.Int, error) {
	h := h381.NewMiMC()
	for _, v := range words {
		n, ok := new(big.Int).SetString(fmt.Sprint(v), 10)
		if !ok || n.Sign() < 0 || n.Cmp(p23Field) >= 0 {
			return nil, fmt.Errorf("noncanonical BLS381 scalar")
		}
		if _, err := h.Write(n.FillBytes(make([]byte, 32))); err != nil {
			return nil, err
		}
	}
	return new(big.Int).SetBytes(h.Sum(nil)), nil
}

type p23Mint struct {
	Digest frontend.Variable `gnark:",public"`
	Local  bnLocal           // same private fields; bnLocal is the curve-neutral serialized signed ledger relation
}

func (c *p23Mint) Define(api frontend.API) error {
	if err := c.Local.asLocal(1).Define(api); err != nil {
		return err
	}
	api.AssertIsEqual(c.Local.Selected, 0)
	l := c.Local.Fields
	api.AssertIsEqual(c.Digest, bnCommit(api, bnWords(p23MintTag, l[:4], l[6:7], l[34:44])))
	return nil
}
func p23Current(name string) (*LocalCircuit, error) {
	d := os.Getenv("P23_PACKETS")
	cl, err := readLocalClaim(filepath.Join(d, name+".claim.json"))
	if err != nil {
		return nil, err
	}
	return loadLocal(filepath.Join(d, name+"-only.json"), name, cl)
}

func TestP23Mints(t *testing.T) {
	dir := os.Getenv("P23_OUT")
	if dir == "" {
		t.Skip("use run.py")
	}
	if _, err := os.Stat(filepath.Join(dir, "mint.vk")); !os.IsNotExist(err) {
		t.Fatal("use fresh output directory or run the join with the existing mint pin")
	}
	sh, err := localShape("mint")
	if err != nil {
		t.Fatal(err)
	}
	start := time.Now()
	cs, err := frontend.Compile(p23Field, r1cs.NewBuilder, &p23Mint{Local: bnPrivate(sh, nil)})
	if err != nil {
		t.Fatal(err)
	}
	n := cs.GetNbConstraints()
	r := map[string]any{"curve": "BLS12-381", "backend": "gnark Groth16", "constraints": n, "inputs": cs.GetNbPublicVariables() - 1, "commitments": len(cs.GetCommitments().CommitmentIndexes()), "compile_s": time.Since(start).Seconds()}
	if err = writeJSON(filepath.Join(dir, "mint.json"), r); err != nil {
		t.Fatal(err)
	}
	t.Logf("real signed mint R1CS %d; generating local per-circuit test setup", n)
	start = time.Now()
	pk, vk, err := native.Setup(cs)
	if err != nil {
		t.Fatal(err)
	}
	r["setup_s"] = time.Since(start).Seconds()
	raw, err := bytesOf(vk)
	if err != nil {
		t.Fatal(err)
	}
	r["vk_sha256"], r["vk_bytes"] = checksum(raw), len(raw)
	if err = os.WriteFile(filepath.Join(dir, "mint.vk"), raw, 0600); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"mint_a", "mint_b"} {
		local, err := p23Current(name)
		if err != nil {
			t.Fatal(err)
		}
		l := local.PI
		dig, err := p23Open(bnWords(p23MintTag, l[:4], l[6:7], l[34:44]))
		if err != nil {
			t.Fatal(err)
		}
		w, err := frontend.NewWitness(&p23Mint{Local: bnPrivate(local, 0), Digest: dig}, p23Field)
		if err != nil {
			t.Fatal(err)
		}
		start = time.Now()
		p, err := native.Prove(cs, pk, w, rec.GetNativeProverOptions(p23Field, p23Field))
		if err != nil {
			t.Fatal(err)
		}
		sec := time.Since(start).Seconds()
		pub, err := w.Public()
		if err != nil {
			t.Fatal(err)
		}
		if err = native.Verify(p, vk, pub, rec.GetNativeVerifierOptions(p23Field, p23Field)); err != nil {
			t.Fatal(err)
		}
		n, err := saveBNObject(filepath.Join(dir, name+".proof"), p)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = saveBNObject(filepath.Join(dir, name+".public"), pub); err != nil {
			t.Fatal(err)
		}
		r[name] = map[string]any{"proof_bytes": n, "prove_s": sec, "digest": dig.String(), "verified": true}
	}
	if err = writeJSON(filepath.Join(dir, "mint.json"), r); err != nil {
		t.Fatal(err)
	}
}
