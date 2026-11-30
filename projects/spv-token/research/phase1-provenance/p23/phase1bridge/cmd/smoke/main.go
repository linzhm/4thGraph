// Command smoke imports a small real ptau and runs Groth16 with BSB22.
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
	"syscall"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/backend/groth16"
	bls "github.com/consensys/gnark/backend/groth16/bls12-381"
	cs "github.com/consensys/gnark/constraint/bls12-381"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	"github.com/consensys/gnark/logger"

	bridge "spv-token-provenance-lab/p23/phase1bridge"
)

// This relation deliberately uses the gnark backend commitment API. It is a
// format/Phase 2 compatibility exercise, separate from token provenance.
type sum struct {
	rounds      int
	Left, Right frontend.Variable
	Total       frontend.Variable `gnark:",public"`
}

func (s *sum) Define(api frontend.API) error {
	api.ToBinary(s.Left, 64)
	api.ToBinary(s.Right, 64)
	api.ToBinary(s.Total, 64)
	api.AssertIsEqual(api.Add(s.Left, s.Right), s.Total)
	challenge, err := api.(frontend.Committer).Commit(s.Left, s.Right)
	if err != nil {
		return err
	}
	api.AssertIsDifferent(challenge, 0)
	if s.rounds > 0 {
		z := api.Add(s.Left, s.Right)
		for i := 0; i < s.rounds; i++ {
			z = api.Mul(api.Add(z, 1+i%29), api.Add(z, 5+i%13))
		}
		api.AssertIsDifferent(z, 0)
	}
	return nil
}
func run(path, pin string, rounds int, once bool, export string) error {
	start := time.Now()
	q := ecc.BLS12_381.ScalarField()
	c, err := frontend.Compile(q, r1cs.NewBuilder, &sum{rounds: rounds})
	if err != nil {
		return err
	}
	n := uint64(1) << bits.Len(uint(c.GetNbConstraints()-1))
	raw := sha256.New()
	if _, err = c.WriteTo(raw); err != nil {
		return err
	}
	csDigest := fmt.Sprintf("%x", raw.Sum(nil))
	imported, metadata, err := bridge.Load(path, pin, n)
	if err != nil {
		return err
	}
	importS := time.Since(start).Seconds()
	start = time.Now()
	flow := bridge.LocalPhase2
	if once {
		flow = bridge.SingleInitialization
	}
	pk, vk, stages, err := flow(c.(*cs.R1CS), imported)
	if err != nil {
		return err
	}
	setupS := time.Since(start).Seconds()
	if len(vk.(*bls.VerifyingKey).CommitmentKeys) != 1 {
		return fmt.Errorf("expected a BSB22 verification key")
	}
	w, err := frontend.NewWitness(&sum{rounds: rounds, Left: 30, Right: 40, Total: 70}, q)
	if err != nil {
		return err
	}
	if export != "" {
		if err = os.Mkdir(export, 0700); err != nil {
			return err
		}
		for name, obj := range map[string]io.WriterTo{"sample.r1cs": c, "sample.wtns": w} {
			f, err := os.Create(filepath.Join(export, name))
			if err != nil {
				return err
			}
			_, err = obj.WriteTo(f)
			ce := f.Close()
			if err != nil {
				return err
			}
			if ce != nil {
				return ce
			}
		}
	}
	start = time.Now()
	proof, err := groth16.Prove(c, pk, w)
	if err != nil {
		return err
	}
	proveS := time.Since(start).Seconds()
	pub, err := w.Public()
	if err != nil {
		return err
	}
	start = time.Now()
	if err = groth16.Verify(proof, vk, pub); err != nil {
		return err
	}
	verifyS := time.Since(start).Seconds()
	wrong, err := frontend.NewWitness(&sum{Total: 71}, q, frontend.PublicOnly())
	if err != nil {
		return err
	}
	if err = groth16.Verify(proof, vk, wrong); err == nil {
		return fmt.Errorf("changed public sum accepted")
	}
	digest := sha256.New()
	vkBytes, err := vk.WriteTo(digest)
	if err != nil {
		return err
	}
	vkSHA := fmt.Sprintf("%x", digest.Sum(nil))
	digest.Reset()
	proofBytes, err := proof.WriteTo(digest)
	if err != nil {
		return err
	}
	internal, secret, public := c.GetNbVariables()
	var usage syscall.Rusage
	if err := syscall.Getrusage(syscall.RUSAGE_SELF, &usage); err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(map[string]any{
		"curve": "BLS12-381", "relation": "64-bit committed private sum", "r1cs_sha256": csDigest, "rows": c.GetNbConstraints(),
		"public_elements": c.GetNbPublicVariables() - 1, "ptau": metadata, "commitment_keys": len(vk.(*bls.VerifyingKey).CommitmentKeys),
		"proof_commitments": len(proof.(*bls.Proof).Commitments), "phase2": "local ephemeral, verified with gnark Initialize/Verify/Seal",
		"single_initialization": once, "stage_timings": stages, "GOMAXPROCS": runtime.GOMAXPROCS(0), "peak_rss_kib": usage.Maxrss, "calibration_rounds": rounds, "wires": internal + secret + public, "verified": true, "wrong_public_sum_rejected": true, "vk_sha256": vkSHA, "vk_bytes": vkBytes,
		"proof_sha256": fmt.Sprintf("%x", digest.Sum(nil)), "proof_bytes": proofBytes,
		"compile_and_import_s": importS, "local_phase2_s": setupS, "prove_s": proveS, "verify_s": verifyS,
	})
}
func main() {
	file := flag.String("ptau", "", "BLS12-381 snarkjs .ptau")
	pin := flag.String("sha256", "", "expected SHA-256 of complete input file")
	rounds := flag.Int("rounds", 0, "extra constrained multiplications for medium-domain calibration")
	once := flag.Bool("single-init", false, "verify against the saved initial state and reuse its evaluations")
	export := flag.String("export", "", "new directory for calibration R1CS and witness")
	flag.Parse()
	logger.Disable()
	if err := run(*file, *pin, *rounds, *once, *export); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
