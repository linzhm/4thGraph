// Measure a fixed-key outer Groth16 circuit over actual Demo-70 spend proofs.
package main

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"math/big"
	"math/bits"
	"os"
	"path/filepath"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	curve "github.com/consensys/gnark-crypto/ecc/bls12-381"
	"github.com/consensys/gnark-crypto/ecc/bls12-381/fp"
	"github.com/consensys/gnark-crypto/ecc/bls12-381/fr"
	groth16 "github.com/consensys/gnark/backend/groth16"
	native "github.com/consensys/gnark/backend/groth16/bls12-381"
	"github.com/consensys/gnark/constraint"
	blscs "github.com/consensys/gnark/constraint/bls12-381"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	"github.com/consensys/gnark/logger"
	bls "github.com/consensys/gnark/std/algebra/emulated/sw_bls12381"
	"github.com/consensys/gnark/std/math/emulated"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

type proof = rec.Proof[bls.G1Affine, bls.G2Affine]
type key = rec.VerifyingKey[bls.G1Affine, bls.G2Affine, bls.GTEl]
type publicSignals = rec.Witness[bls.ScalarField]

type circuit struct {
	Proof   proof
	Signals publicSignals `gnark:",public"`
	Key     key           `gnark:"-"`
}

func (c *circuit) Define(api frontend.API) error {
	verifier, err := rec.NewVerifier[bls.ScalarField, bls.G1Affine, bls.G2Affine, bls.GTEl](api)
	if err != nil {
		return err
	}
	return verifier.AssertProof(c.Key, c.Proof, c.Signals, rec.WithSubgroupCheck())
}

func fieldElement(text string, modulus *big.Int) (*big.Int, error) {
	value, ok := new(big.Int).SetString(text, 10)
	if !ok || value.String() != text || value.Sign() < 0 || value.Cmp(modulus) >= 0 {
		return nil, errors.New("noncanonical field element")
	}
	return value, nil
}

func readG1(point []string) (curve.G1Affine, error) {
	var result curve.G1Affine
	if len(point) != 3 || point[2] != "1" {
		return result, errors.New("expected snarkjs affine G1 encoding")
	}
	x, err := fieldElement(point[0], fp.Modulus())
	if err != nil {
		return result, err
	}
	y, err := fieldElement(point[1], fp.Modulus())
	if err != nil {
		return result, err
	}
	result.X.SetBigInt(x)
	result.Y.SetBigInt(y)
	if result.IsInfinity() || !result.IsInSubGroup() {
		return result, errors.New("invalid BLS12-381 G1 point")
	}
	return result, nil
}

func readG2(point [][]string) (curve.G2Affine, error) {
	var result curve.G2Affine
	if len(point) != 3 || len(point[0]) != 2 || len(point[1]) != 2 || len(point[2]) != 2 ||
		point[2][0] != "1" || point[2][1] != "0" {
		return result, errors.New("expected snarkjs affine G2 encoding")
	}
	for i, it := range []*fp.Element{&result.X.A0, &result.X.A1, &result.Y.A0, &result.Y.A1} {
		value, err := fieldElement(point[i/2][i%2], fp.Modulus())
		if err != nil {
			return result, err
		}
		it.SetBigInt(value)
	}
	if result.IsInfinity() || !result.IsInSubGroup() {
		return result, errors.New("invalid BLS12-381 G2 point")
	}
	return result, nil
}

// Only key coordinates needed by the verifier are imported. Gnark recomputes
// the pairing constants from the independently pinned snarkjs key.
func loadKey(path, pin string) (key, error) {
	var result key
	var file struct {
		Protocol string     `json:"protocol"`
		Curve    string     `json:"curve"`
		Public   int        `json:"nPublic"`
		Alpha    []string   `json:"vk_alpha_1"`
		Beta     [][]string `json:"vk_beta_2"`
		Gamma    [][]string `json:"vk_gamma_2"`
		Delta    [][]string `json:"vk_delta_2"`
		IC       [][]string `json:"IC"`
	}
	raw, err := readPinned(path, pin)
	if err != nil {
		return result, err
	}
	if err := json.Unmarshal(raw, &file); err != nil {
		return result, err
	}
	if file.Protocol != "groth16" || file.Curve != "bls12381" || file.Public != 4 || len(file.IC) != 5 {
		return result, errors.New("expected a standard four-input BLS12-381 Groth16 key")
	}
	vk := new(native.VerifyingKey)
	vk.G1.Alpha, err = readG1(file.Alpha)
	if err != nil {
		return result, err
	}
	vk.G1.K = make([]curve.G1Affine, len(file.IC))
	for i, p := range file.IC {
		if vk.G1.K[i], err = readG1(p); err != nil {
			return result, err
		}
	}
	for i, dst := range []*curve.G2Affine{&vk.G2.Beta, &vk.G2.Gamma, &vk.G2.Delta} {
		if *dst, err = readG2([][][]string{file.Beta, file.Gamma, file.Delta}[i]); err != nil {
			return result, err
		}
	}
	return rec.ValueOfVerifyingKeyFixed[bls.G1Affine, bls.G2Affine, bls.GTEl](vk)
}

func readPinned(path, pin string) ([]byte, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	if fmt.Sprintf("%x", sha256.Sum256(raw)) != pin {
		return nil, errors.New("verification key differs from the independent SHA-256 pin")
	}
	return raw, nil
}

func assignment(proofPath, signalPath string) (circuit, error) {
	var result circuit
	var file struct {
		Protocol string     `json:"protocol"`
		Curve    string     `json:"curve"`
		A        []string   `json:"pi_a"`
		B        [][]string `json:"pi_b"`
		C        []string   `json:"pi_c"`
	}
	raw, err := os.ReadFile(proofPath)
	if err != nil {
		return result, err
	}
	if err := json.Unmarshal(raw, &file); err != nil {
		return result, err
	}
	if file.Protocol != "groth16" || file.Curve != "bls12381" {
		return result, errors.New("expected a BLS12-381 Groth16 proof")
	}
	n := new(native.Proof)
	if n.Ar, err = readG1(file.A); err != nil {
		return result, err
	}
	if n.Bs, err = readG2(file.B); err != nil {
		return result, err
	}
	if n.Krs, err = readG1(file.C); err != nil {
		return result, err
	}
	if result.Proof, err = rec.ValueOfProof[bls.G1Affine, bls.G2Affine](n); err != nil {
		return result, err
	}
	result.Signals, err = readSignals(signalPath)
	return result, err
}

func readSignals(path string) (publicSignals, error) {
	var result publicSignals
	var signals []string
	raw, err := os.ReadFile(path)
	if err != nil {
		return result, err
	}
	if err := json.Unmarshal(raw, &signals); err != nil {
		return result, err
	}
	if len(signals) != 4 {
		return result, errors.New("expected two policy limbs and two ForkID digest limbs")
	}
	for _, limb := range signals {
		value, err := fieldElement(limb, new(big.Int).Lsh(big.NewInt(1), 128))
		if err != nil {
			return result, err
		}
		var scalar fr.Element
		scalar.SetBigInt(value)
		result.Public = append(result.Public, bls.NewScalar(scalar))
	}
	return result, nil
}

func writeObject(path string, object io.WriterTo) (int64, error) {
	file, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
	if err != nil {
		return 0, err
	}
	count, writeErr := object.WriteTo(file)
	return count, errors.Join(writeErr, file.Close())
}

func issueOuter(cs constraint.ConstraintSystem, directory string, spends []circuit, report map[string]any) error {
	if err := os.Mkdir(directory, 0o700); err != nil {
		return err
	}
	start := time.Now()
	pk, vk, err := groth16.Setup(cs)
	if err != nil {
		return err
	}
	report["local_test_setup_seconds"] = time.Since(start).Seconds()
	vkPath := filepath.Join(directory, "outer.vk")
	if _, err := writeObject(vkPath, vk); err != nil {
		return err
	}
	raw, err := os.ReadFile(vkPath)
	if err != nil {
		return err
	}
	report["outer_test_vk_sha256"] = fmt.Sprintf("%x", sha256.Sum256(raw))
	outer := ecc.BLS12_381.ScalarField()
	wrong := []circuit{{Proof: spends[0].Proof, Signals: spends[1].Signals}}
	for _, index := range []int{0, 2} {
		signals := append([]emulated.Element[bls.ScalarField](nil), spends[0].Signals.Public...)
		signals[index] = bls.NewScalar(fr.NewElement(1))
		wrong = append(wrong, circuit{Proof: spends[0].Proof, Signals: publicSignals{Public: signals}})
	}
	for i, value := range wrong {
		witness, err := frontend.NewWitness(&value, outer)
		if err != nil {
			return err
		}
		_, err = groth16.Prove(cs, pk, witness)
		var unsatisfied *blscs.UnsatisfiedConstraintError
		if !errors.As(err, &unsatisfied) {
			return fmt.Errorf("invalid spend %d should fail a circuit constraint, got %v", i+1, err)
		}
	}
	report["wrong_policy_sighash_or_swapped_proof_rejected"] = len(wrong)
	measurements := make([]map[string]any, 0, len(spends))
	for i, value := range spends {
		w, err := frontend.NewWitness(&value, outer)
		if err != nil {
			return err
		}
		start := time.Now()
		p, err := groth16.Prove(cs, pk, w)
		seconds := time.Since(start).Seconds()
		if err != nil {
			return err
		}
		pub, err := w.Public()
		if err != nil {
			return err
		}
		if err := groth16.Verify(p, vk, pub); err != nil {
			return err
		}
		wrong, err := frontend.NewWitness(&spends[1-i], outer, frontend.PublicOnly())
		if err != nil {
			return err
		}
		if groth16.Verify(p, vk, wrong) == nil {
			return errors.New("outer proof accepted the other spend's public signals")
		}
		prefix := filepath.Join(directory, fmt.Sprintf("spend-%d", i+1))
		proofBytes, err := writeObject(prefix+".proof", p)
		if err != nil {
			return err
		}
		publicBytes, err := writeObject(prefix+".public", pub)
		if err != nil {
			return err
		}
		measurements = append(measurements, map[string]any{"proof_bytes": proofBytes, "public_witness_bytes": publicBytes,
			"prove_seconds": seconds, "cross_spend_verification_rejected": true})
	}
	report["outer_proof_generated"] = true
	report["matched_proofs_accepted"] = len(spends)
	report["outer_test_proofs"] = measurements
	return nil
}

func run(vkPath, pin string, paths []string, outerDir string) error {
	vk, err := loadKey(vkPath, pin)
	if err != nil {
		return err
	}
	first, err := assignment(paths[0], paths[1])
	if err != nil {
		return err
	}
	second, err := assignment(paths[2], paths[3])
	if err != nil {
		return err
	}
	outer := ecc.BLS12_381.ScalarField()
	start := time.Now()
	cs, err := frontend.Compile(outer, r1cs.NewBuilder, &circuit{Key: vk, Signals: publicSignals{
		Public: make([]emulated.Element[bls.ScalarField], 4),
	}})
	if err != nil {
		return err
	}
	report := map[string]any{"scope": "verify-existing-demo70-spend-proof-in-outer-circuit", "pinned_inner_vk_sha256": pin,
		"constraints": cs.GetNbConstraints(), "domain_log2": bits.Len(uint(cs.GetNbConstraints() - 1)),
		"compile_seconds": time.Since(start).Seconds(), "outer_proof_generated": false}
	if outerDir != "" {
		if err := issueOuter(cs, outerDir, []circuit{first, second}, report); err != nil {
			return err
		}
	}
	return json.NewEncoder(os.Stdout).Encode(report)
}

func main() {
	logger.SetOutput(os.Stderr)
	if len(os.Args) > 1 && (os.Args[1] == "prove-issuance" || os.Args[1] == "verify-issuance") {
		if err := issuanceCommand(os.Args[1], os.Args[2:]); err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		return
	}
	if len(os.Args) > 1 && os.Args[1] == "verify-outer" {
		if err := verifyOuterCommand(os.Args[2:]); err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		return
	}
	vk := flag.String("vk", "", "recipient-selected snarkjs verification key")
	pin := flag.String("vk-sha256", "", "independent SHA-256 pin for the key")
	outerDir := flag.String("outer-dir", "", "new directory for local test-only outer proof artifacts")
	flag.Usage = func() {
		fmt.Fprintln(os.Stderr, "usage: recursive_probe -vk key.json -vk-sha256 HEX [-outer-dir DIR] first.proof.json first.signals.json second.proof.json second.signals.json")
	}
	flag.Parse()
	if *vk == "" || *pin == "" || flag.NArg() != 4 {
		flag.Usage()
		os.Exit(2)
	}
	if err := run(*vk, *pin, flag.Args(), *outerDir); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
