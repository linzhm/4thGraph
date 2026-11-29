// Generate disposable public fixtures. Setup keys and private witnesses stay in this process.
package main

import (
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math/big"
	"os"
	"path/filepath"
	"slices"

	"github.com/consensys/gnark-crypto/ecc"
	bw6 "github.com/consensys/gnark-crypto/ecc/bw6-761"
	"github.com/consensys/gnark-crypto/ecc/bw6-761/fp"
	"github.com/consensys/gnark/backend/groth16"
	native "github.com/consensys/gnark/backend/groth16/bw6-761"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
)

const profile = "groth16-bw6-761-fixed-1-no-commitments-v1"

type square struct {
	Root   frontend.Variable
	Result frontend.Variable `gnark:",public"`
}

func (c *square) Define(api frontend.API) error {
	api.AssertIsEqual(api.Mul(c.Root, c.Root), c.Result)
	return nil
}

func must[T any](value T, err error) T {
	if err != nil {
		panic(err)
	}
	return value
}

func g1(p bw6.G1Affine) [2]string { return coordinates(p.X, p.Y) }
func g2(p bw6.G2Affine) [2]string { return coordinates(p.X, p.Y) }
func coordinates(x, y fp.Element) [2]string {
	xb, yb := x.Bytes(), y.Bytes()
	return [2]string{hex.EncodeToString(xb[:]), hex.EncodeToString(yb[:])}
}

type spec struct {
	Profile string               `json:"profile"`
	VK      map[string][2]string `json:"verification_key"`
	Public  string               `json:"public_input"`
}

func statement(v *native.VerifyingKey, value int64) spec {
	if len(v.G1.K) != 2 || len(v.CommitmentKeys) != 0 || len(v.PublicAndCommitmentCommitted) != 0 {
		panic("expected one input and the no-commitments profile")
	}
	return spec{profile, map[string][2]string{
		"alpha": g1(v.G1.Alpha), "beta": g2(v.G2.Beta), "gamma": g2(v.G2.Gamma),
		"delta": g2(v.G2.Delta), "ic0": g1(v.G1.K[0]), "ic1": g1(v.G1.K[1]),
	}, fmt.Sprintf("%096x", value)}
}

func proof(p *native.Proof) string {
	if len(p.Commitments) != 0 || !p.CommitmentPok.IsInfinity() {
		panic("expected conventional Groth16 proof")
	}
	var packet []byte
	for _, element := range []fp.Element{p.Ar.X, p.Ar.Y, p.Bs.X, p.Bs.Y, p.Krs.X, p.Krs.Y} {
		raw := element.Bytes()
		slices.Reverse(raw[:])
		packet = append(packet, raw[:]...)
	}
	return hex.EncodeToString(packet)
}

func write(dir, name string, value any) {
	raw := must(json.MarshalIndent(value, "", "  "))
	if err := os.WriteFile(filepath.Join(dir, name+".json"), append(raw, '\n'), 0644); err != nil {
		panic(err)
	}
}

func main() {
	if len(os.Args) != 2 && (len(os.Args) != 3 || (os.Args[2] != "--comparison-only" && os.Args[2] != "--runtime-boundaries")) {
		panic("usage: go run . FIXTURE_DIR [--comparison-only|--runtime-boundaries]")
	}
	dir := os.Args[1]
	if err := os.MkdirAll(dir, 0755); err != nil {
		panic(err)
	}
	writeComparison(dir)
	if len(os.Args) == 3 && os.Args[2] == "--comparison-only" {
		return
	}
	field := ecc.BW6_761.ScalarField()
	circuit := must(frontend.Compile(field, r1cs.NewBuilder, &square{}))
	pk, key, err := groth16.Setup(circuit)
	if err != nil {
		panic(err)
	}
	otherPK, otherKey, err := groth16.Setup(circuit)
	if err != nil {
		panic(err)
	}
	vk := key.(*native.VerifyingKey)
	secondVK := otherKey.(*native.VerifyingKey)
	w9 := must(frontend.NewWitness(&square{Root: 3, Result: 9}, field))
	w16 := must(frontend.NewWitness(&square{Root: 4, Result: 16}, field))
	pub9, pub16 := must(w9.Public()), must(w16.Public())
	p9 := must(groth16.Prove(circuit, pk, w9)).(*native.Proof)
	p9b := must(groth16.Prove(circuit, pk, w9)).(*native.Proof)
	p16 := must(groth16.Prove(circuit, pk, w16)).(*native.Proof)
	pOther := must(groth16.Prove(circuit, otherPK, w9)).(*native.Proof)
	for _, check := range []error{groth16.Verify(p9, vk, pub9), groth16.Verify(p9b, vk, pub9),
		groth16.Verify(p16, vk, pub16), groth16.Verify(pOther, secondVK, pub9)} {
		if check != nil {
			panic(check)
		}
	}
	wrong := *p9
	wrong.Krs = p9b.Krs
	if groth16.Verify(p16, vk, pub9) == nil || groth16.Verify(p9, secondVK, pub9) == nil ||
		groth16.Verify(&wrong, vk, pub9) == nil {
		panic("native negative fixture accepted")
	}
	// The small-order point mutations used by the Script replay are on-curve.
	g1Torsion := bw6.G1Affine{X: fp.One()}
	g2Torsion := bw6.G2Affine{}
	g2Torsion.Y.SetUint64(2)
	var g1Double bw6.G1Affine
	g1Double.Double(&g1Torsion)
	var g2Double, g2Triple bw6.G2Affine
	g2Double.Double(&g2Torsion)
	g2Triple.Add(&g2Double, &g2Torsion)
	if !g1Torsion.IsOnCurve() || g1Torsion.IsInfinity() || !g1Double.IsInfinity() ||
		!g2Torsion.IsOnCurve() || g2Torsion.IsInfinity() || !g2Triple.IsInfinity() {
		panic("unexpected small-order fixtures")
	}
	write(dir, "public-9", statement(vk, 9))
	write(dir, "public-16", statement(vk, 16))
	write(dir, "other-vk", statement(secondVK, 9))
	proofs := map[string]string{
		"public-9": proof(p9), "public-9-second": proof(p9b), "public-16": proof(p16),
		"other-vk": proof(pOther), "wrong-c": proof(&wrong),
	}
	if len(os.Args) == 3 {
		for name, root := range map[string]*big.Int{
			"public-0": new(big.Int), "public-top-bit": new(big.Int).Lsh(big.NewInt(1), 188),
		} {
			value := new(big.Int).Mul(root, root)
			witness := must(frontend.NewWitness(&square{Root: root, Result: value}, field))
			p := must(groth16.Prove(circuit, pk, witness)).(*native.Proof)
			if err := groth16.Verify(p, vk, must(witness.Public())); err != nil {
				panic(err)
			}
			input := statement(vk, 0)
			input.Public = fmt.Sprintf("%096x", value)
			write(dir, name, input)
			proofs[name] = proof(p)
		}
	}
	write(dir, "proofs", proofs)
}
