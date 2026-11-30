//go:build preparedprobe

// Command prepared is built only by prepared_overlay.py. Its hook is absent
// from production gnark and from the ordinary phase1bridge module.
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"flag"
	"fmt"
	"github.com/consensys/gnark-crypto/ecc"
	curve "github.com/consensys/gnark-crypto/ecc/bls12-381"
	"github.com/consensys/gnark/backend/groth16"
	phase "github.com/consensys/gnark/backend/groth16/bls12-381/mpcsetup"
	cs "github.com/consensys/gnark/constraint/bls12-381"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	"github.com/consensys/gnark/logger"
	"io"
	"os"
	bridge "spv-token-provenance-lab/p23/phase1bridge"
	"time"
)

type relation struct {
	X      frontend.Variable
	Y      frontend.Variable `gnark:",public"`
	rounds int
}

func (c *relation) Define(api frontend.API) error {
	api.AssertIsEqual(c.Y, api.Mul(c.X, c.X))
	h, err := api.(frontend.Committer).Commit(c.X)
	if err != nil {
		return err
	}
	api.AssertIsDifferent(h, 0)
	z := c.X
	for i := 0; i < c.rounds; i++ {
		z = api.Mul(api.Add(z, 1+i%7), api.Add(z, 2+i%5))
	}
	api.AssertIsDifferent(z, 0)
	return nil
}
func checksum(v io.WriterTo) (string, error) {
	h := sha256.New()
	_, err := v.WriteTo(h)
	return fmt.Sprintf("%x", h.Sum(nil)), err
}
func run(path, pin string, power uint) error {
	if power < 5 || power > 12 {
		return fmt.Errorf("small fixture probe supports domains 2^5 through 2^12")
	}
	n := 1 << power
	var tables bridge.Prepared
	common, meta, err := bridge.LoadPrepared(path, pin, uint64(n), &tables)
	if err != nil {
		return err
	}
	start := time.Now()
	ref1, ref2, refA, refB := phase.BridgeReference(common, n)
	var step int
	for i := 1; i < n; i += 2 {
		if tables.Tau1[i].Equal(&ref1[1]) {
			step = i
			break
		}
	}
	if step == 0 {
		return fmt.Errorf("no root/index mapping from prepared tau1 to gnark")
	}
	mapped := bridge.Prepared{Tau1: make([]curve.G1Affine, n), Tau2: make([]curve.G2Affine, n), Alpha1: make([]curve.G1Affine, n), Beta1: make([]curve.G1Affine, n)}
	for i := 0; i < n; i++ {
		j := i * step % n
		if !ref1[i].Equal(&tables.Tau1[j]) || !ref2[i].Equal(&tables.Tau2[j]) || !refA[i].Equal(&tables.Alpha1[j]) || !refB[i].Equal(&tables.Beta1[j]) {
			return fmt.Errorf("prepared/reference mismatch at gnark index %d, ptau index %d", i, j)
		}
		mapped.Tau1[i], mapped.Tau2[i], mapped.Alpha1[i], mapped.Beta1[i] = tables.Tau1[j], tables.Tau2[j], tables.Alpha1[j], tables.Beta1[j]
	}
	compareS := time.Since(start).Seconds()
	q := ecc.BLS12_381.ScalarField()
	compiled, err := frontend.Compile(q, r1cs.NewBuilder, &relation{rounds: n - 20})
	if err != nil {
		return err
	}
	c := compiled.(*cs.R1CS)
	// Clone the untouched prepared-table initial state as the participant's
	// state. Verify the one contribution with saved evaluations and compare
	// against the stock library's recomputation with all four FFTs.
	phase.BridgeDiagnosticTables = func(input *phase.SrsCommons, domain int) ([]curve.G1Affine, []curve.G2Affine, []curve.G1Affine, []curve.G1Affine) {
		if input != common || domain != n {
			panic("unexpected SRS or domain")
		}
		return mapped.Tau1, mapped.Tau2, mapped.Alpha1, mapped.Beta1
	}
	prev := new(phase.Phase2)
	start = time.Now()
	evals := prev.Initialize(c, common)
	preparedInitS := time.Since(start).Seconds()
	phase.BridgeDiagnosticTables = nil
	var initial bytes.Buffer
	if _, err = prev.WriteTo(&initial); err != nil {
		return err
	}
	actor := new(phase.Phase2)
	if _, err = actor.ReadFrom(&initial); err != nil {
		return err
	}
	actor.Contribute()
	var accepted bytes.Buffer
	if _, err = actor.WriteTo(&accepted); err != nil {
		return err
	}
	comparison := new(phase.Phase2)
	if _, err = comparison.ReadFrom(&accepted); err != nil {
		return err
	}
	if err = prev.Verify(actor); err != nil {
		return err
	}
	beacon := []byte("prepared table phase2 equivalence v1")
	p1, v1 := actor.Seal(common, &evals, beacon)
	p2, v2, err := phase.VerifyPhase2(c, common, beacon, comparison)
	if err != nil {
		return err
	}
	pk1, err := checksum(p1)
	if err != nil {
		return err
	}
	pk2, err := checksum(p2)
	if err != nil {
		return err
	}
	vk1, err := checksum(v1)
	if err != nil {
		return err
	}
	vk2, err := checksum(v2)
	if err != nil {
		return err
	}
	if pk1 != pk2 || vk1 != vk2 {
		return fmt.Errorf("same contribution produced different complete PK/VK")
	}
	w, err := frontend.NewWitness(&relation{X: 11, Y: 121}, q)
	if err != nil {
		return err
	}
	proof, err := groth16.Prove(c, p1, w)
	if err != nil {
		return err
	}
	pub, err := w.Public()
	if err != nil {
		return err
	}
	if err = groth16.Verify(proof, v2, pub); err != nil {
		return err
	}
	wrong, err := frontend.NewWitness(&relation{Y: 120}, q, frontend.PublicOnly())
	if err != nil {
		return err
	}
	if err = groth16.Verify(proof, v2, wrong); err == nil {
		return fmt.Errorf("changed claim accepted")
	}
	return json.NewEncoder(os.Stdout).Encode(map[string]any{"ptau": meta, "rows": c.GetNbConstraints(), "gnark_index_to_file_index_multiplier": step,
		"prepared_points_compared": 4 * n, "all_tables_match": true, "reference_fft_and_compare_wall_s": compareS, "prepared_initialization_wall_s": preparedInitS,
		"same_contribution_same_pk_vk": true, "pk_sha256": pk1, "vk_sha256": vk1, "bsb22_proof_verified_by_stock_vk": true, "wrong_claim_rejected": true, "scope": "small-domain experimental table injection"})
}
func main() {
	f := flag.String("ptau", "", "prepared artifact")
	s := flag.String("sha256", "", "pinned digest")
	p := flag.Uint("power", 8, "small domain exponent")
	flag.Parse()
	logger.Disable()
	if err := run(*f, *s, *p); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
