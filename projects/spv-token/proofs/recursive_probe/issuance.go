package main

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"math/big"
	"math/bits"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	"github.com/consensys/gnark/std/hash"
	"github.com/consensys/gnark/std/hash/sha2"
	"github.com/consensys/gnark/std/math/uints"
)

const issuanceDomain = "4thGraph/demo70/anchored-issuance/v1\x00"

type issuanceLayout struct {
	prefix, anchor, rightOutput, mintOutput []byte
	mintOutputHash                          [32]byte
	rightUnlockingLen, mintUnlockingLen     int
}

type issuanceCircuit struct {
	RightUnlocking []uints.U8
	MintUnlocking  []uints.U8
	Claim          [2]frontend.Variable `gnark:",public"`
	Layout         *issuanceLayout      `gnark:"-"`
}

func transactionParts(unlockingLen int, output []byte) (header, scriptLen, footer []byte) {
	// Demo-70 native issuance uses version 2, one input, one output, a final
	// sequence, and locktime zero. The single output is a policy constant.
	header = []byte{2, 0, 0, 0, 1}
	if unlockingLen < 253 {
		scriptLen = []byte{byte(unlockingLen)}
	} else {
		scriptLen = binary.LittleEndian.AppendUint16([]byte{253}, uint16(unlockingLen))
	}
	footer = slices.Concat([]byte{255, 255, 255, 255, 1}, output, []byte{0, 0, 0, 0})
	return
}

func transactionBytes(outpoint, unlocking []uints.U8, output []byte) []uints.U8 {
	header, scriptLen, footer := transactionParts(len(unlocking), output)
	return slices.Concat(uints.NewU8Array(header), outpoint, uints.NewU8Array(scriptLen), unlocking, uints.NewU8Array(footer))
}

func (c *issuanceCircuit) Define(api frontend.API) error {
	var hashers [5]hash.BinaryHasher
	for i := range hashers {
		hasher, err := sha2.New(api)
		if err != nil {
			return err
		}
		hashers[i] = hasher
	}
	byteAPI, err := uints.NewBytes(api)
	if err != nil {
		return err
	}
	sum := func(index int, data []uints.U8) []uints.U8 {
		hashers[index].Write(data)
		return hashers[index].Sum()
	}
	right := transactionBytes(uints.NewU8Array(c.Layout.anchor), c.RightUnlocking, c.Layout.rightOutput)
	rightID := sum(1, sum(0, right))
	voutZero := uints.NewU8Array([]byte{0, 0, 0, 0})
	mint := transactionBytes(slices.Concat(rightID, voutZero), c.MintUnlocking, c.Layout.mintOutput)
	mintID := sum(3, sum(2, mint))
	claim := sum(4, slices.Concat(uints.NewU8Array(c.Layout.prefix), mintID, voutZero, uints.NewU8Array(c.Layout.mintOutputHash[:])))
	for i := range c.Claim {
		var limb frontend.Variable = 0
		for _, octet := range claim[i*16 : (i+1)*16] {
			limb = api.Add(api.Mul(limb, 256), byteAPI.Value(octet))
		}
		api.AssertIsEqual(c.Claim[i], limb)
	}
	return nil
}

func decodeHex(value string, want int) ([]byte, error) {
	raw, err := hex.DecodeString(value)
	if err != nil || len(raw) != want {
		return nil, fmt.Errorf("expected %d hex-encoded bytes", want)
	}
	return raw, nil
}

func readJSON[T any](path string) (T, error) {
	var result T
	raw, err := os.ReadFile(path)
	if err == nil {
		err = json.Unmarshal(raw, &result)
	}
	return result, err
}

func loadIssuance(path, pin string) (*issuanceLayout, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	if fmt.Sprintf("%x", sha256.Sum256(raw)) != pin {
		return nil, errors.New("issuance policy differs from the independently selected SHA-256 pin")
	}
	var record struct {
		Schema         string `json:"schema"`
		Profile        string `json:"profile_sha256"`
		Anchor         string `json:"anchor_wire"`
		RightOutput    string `json:"right_output"`
		MintOutput     string `json:"mint_output"`
		RightUnlocking int    `json:"right_unlocking_bytes"`
		MintUnlocking  int    `json:"mint_unlocking_bytes"`
	}
	if err := json.Unmarshal(raw, &record); err != nil {
		return nil, err
	}
	if record.Schema != "spv-token.managed-issuance-proof/1" || record.RightUnlocking < 1 || record.RightUnlocking > 65535 ||
		record.MintUnlocking < 1 || record.MintUnlocking > 65535 {
		return nil, errors.New("expected the fixed-layout Demo-70 single-right issuance policy")
	}
	profile, err := decodeHex(record.Profile, 32)
	if err != nil {
		return nil, err
	}
	anchor, err := decodeHex(record.Anchor, 36)
	if err != nil {
		return nil, err
	}
	right, err := hex.DecodeString(record.RightOutput)
	if err != nil || len(right) < 10 {
		return nil, errors.New("expected the approved serialized right output")
	}
	mint, err := hex.DecodeString(record.MintOutput)
	if err != nil || len(mint) < 10 {
		return nil, errors.New("expected the approved serialized mint output")
	}
	rightHash := sha256.Sum256(right)
	return &issuanceLayout{prefix: slices.Concat([]byte(issuanceDomain), profile, anchor, rightHash[:]),
		anchor: anchor, rightOutput: right, mintOutput: mint, mintOutputHash: sha256.Sum256(mint),
		rightUnlockingLen: record.RightUnlocking, mintUnlockingLen: record.MintUnlocking}, nil
}

func (layout *issuanceLayout) expectation(path string) (issuanceCircuit, string, error) {
	var result issuanceCircuit
	want, err := readJSON[struct {
		Outpoint string `json:"outpoint"`
		Output   string `json:"output_sha256"`
	}](path)
	if err != nil {
		return result, "", err
	}
	id, vout, ok := strings.Cut(want.Outpoint, ":")
	if !ok || vout != "0" || want.Output != fmt.Sprintf("%x", layout.mintOutputHash) {
		return result, "", errors.New("expected the approved output at mint vout 0")
	}
	wire, err := decodeHex(id, 32)
	if err != nil {
		return result, "", err
	}
	slices.Reverse(wire)
	claim := sha256.Sum256(slices.Concat(layout.prefix, wire, []byte{0, 0, 0, 0}, layout.mintOutputHash[:]))
	for i := range result.Claim {
		result.Claim[i] = new(big.Int).SetBytes(claim[i*16 : (i+1)*16])
	}
	return result, want.Outpoint, nil
}

func proveIssuance(layout *issuanceLayout, witnessPath, expectationPath, out string) error {
	a, outpoint, err := layout.expectation(expectationPath)
	if err != nil {
		return err
	}
	secret, err := readJSON[struct {
		Right string `json:"right_unlocking"`
		Mint  string `json:"mint_unlocking"`
	}](witnessPath)
	if err != nil {
		return err
	}
	right, err := decodeHex(secret.Right, layout.rightUnlockingLen)
	if err != nil {
		return err
	}
	mint, err := decodeHex(secret.Mint, layout.mintUnlockingLen)
	if err != nil {
		return err
	}
	a.RightUnlocking, a.MintUnlocking = uints.NewU8Array(right), uints.NewU8Array(mint)
	shape := &issuanceCircuit{Layout: layout, RightUnlocking: make([]uints.U8, len(right)), MintUnlocking: make([]uints.U8, len(mint))}
	field := ecc.BLS12_381.ScalarField()
	start := time.Now()
	cs, err := frontend.Compile(field, r1cs.NewBuilder, shape)
	if err != nil {
		return err
	}
	report := map[string]any{"scope": "managed-demo70-consensus-anchored-issuance", "outpoint": outpoint,
		"constraints": cs.GetNbConstraints(), "domain_log2": bits.Len(uint(cs.GetNbConstraints() - 1)),
		"compile_seconds": time.Since(start).Seconds(), "proof_generated": false}
	if out != "" {
		if err := os.Mkdir(out, 0o700); err != nil {
			return err
		}
		start = time.Now()
		pk, vk, err := groth16.Setup(cs)
		if err != nil {
			return err
		}
		report["local_test_setup_seconds"] = time.Since(start).Seconds()
		path := filepath.Join(out, "issuance.vk")
		if _, err := writeObject(path, vk); err != nil {
			return err
		}
		raw, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		pin := fmt.Sprintf("%x", sha256.Sum256(raw))
		if err := os.WriteFile(filepath.Join(out, "issuance-vk.sha256"), []byte(pin+"\n"), 0o600); err != nil {
			return err
		}
		witness, err := frontend.NewWitness(&a, field)
		if err != nil {
			return err
		}
		start = time.Now()
		proof, err := groth16.Prove(cs, pk, witness)
		if err != nil {
			return err
		}
		report["prove_seconds"] = time.Since(start).Seconds()
		pub, err := witness.Public()
		if err != nil {
			return err
		}
		if err := groth16.Verify(proof, vk, pub); err != nil {
			return err
		}
		size, err := writeObject(filepath.Join(out, "issuance.proof"), proof)
		if err != nil {
			return err
		}
		report["proof_generated"], report["proof_bytes"], report["test_vk_sha256"] = true, size, pin
	}
	return json.NewEncoder(os.Stdout).Encode(report)
}

func verifyIssuance(layout *issuanceLayout, expected, vkPath, vkPin, proofPath string) error {
	a, outpoint, err := layout.expectation(expected)
	if err != nil {
		return err
	}
	keyBytes, err := readPinned(vkPath, vkPin)
	if err != nil {
		return err
	}
	vk := groth16.NewVerifyingKey(ecc.BLS12_381)
	if err := decodeObject(vk, keyBytes); err != nil {
		return err
	}
	packet, err := os.ReadFile(proofPath)
	if err != nil {
		return err
	}
	proof := groth16.NewProof(ecc.BLS12_381)
	if err := decodeObject(proof, packet); err != nil {
		return err
	}
	pub, err := frontend.NewWitness(&a, ecc.BLS12_381.ScalarField(), frontend.PublicOnly())
	if err != nil {
		return err
	}
	if err := groth16.Verify(proof, vk, pub); err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(map[string]any{"scope": "issuance-wire-claim", "outpoint": outpoint,
		"verified": true, "chain_inclusion": "requires-selected-chain-evidence", "test_vk_sha256": vkPin})
}

func issuanceCommand(command string, args []string) error {
	flags := flag.NewFlagSet(command, flag.ContinueOnError)
	policy := flags.String("policy", "", "locally approved fixed issuance layout")
	policyPin := flags.String("policy-sha256", "", "independent SHA-256 digest of the layout")
	expected := flags.String("expect", "", "exact expected mint outpoint and serialized output digest")
	var witness, out, vk, pin, packet *string
	if command == "prove-issuance" {
		witness = flags.String("witness", "", "the two signed unlocking scripts")
		out = flags.String("out", "", "new directory for test-only issuance proof artifacts")
	} else {
		vk = flags.String("vk", "", "locally approved issuance test verification key")
		pin = flags.String("vk-sha256", "", "independent SHA-256 digest of the test key")
		packet = flags.String("proof", "", "detached issuance proof")
	}
	if err := flags.Parse(args); err != nil {
		return err
	}
	if *policy == "" || *policyPin == "" || *expected == "" || flags.NArg() != 0 {
		return errors.New("provide -policy, -policy-sha256 and -expect")
	}
	layout, err := loadIssuance(*policy, *policyPin)
	if err != nil {
		return err
	}
	if command == "prove-issuance" {
		if *witness == "" {
			return errors.New("provide -witness")
		}
		return proveIssuance(layout, *witness, *expected, *out)
	}
	if *vk == "" || *pin == "" || *packet == "" {
		return errors.New("provide -vk, -vk-sha256 and -proof")
	}
	return verifyIssuance(layout, *expected, *vk, *pin, *packet)
}
