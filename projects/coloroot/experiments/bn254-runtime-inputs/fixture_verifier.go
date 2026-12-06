// Offline-only harness. This emits an interpreter test program, not a contract.
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math/big"
	"os"

	"github.com/bsv-blockchain/go-sdk/script"
	"github.com/bsv-blockchain/go-sdk/script/interpreter"
	"github.com/consensys/gnark-crypto/ecc/bn254/fp"
	"github.com/consensys/gnark-crypto/ecc/bn254/fr"
	"github.com/icellan/runar/compilers/go/codegen"
	"github.com/icellan/runar/compilers/go/compiler"
	"github.com/icellan/runar/packages/runar-go/bn254witness"
)

const arity = 5

type proof struct {
	A, B, C []string
}

type fixtureCase struct {
	Name   string
	Public []string
	Proof  proof
}

type request struct {
	VK    string
	Cases []fixtureCase
}

func fieldElements(raw []string, count int, modulus *big.Int) ([]*big.Int, error) {
	if len(raw) != count {
		return nil, fmt.Errorf("expected %d field elements, got %d", count, len(raw))
	}
	out := make([]*big.Int, count)
	for index, encoded := range raw {
		value, ok := new(big.Int).SetString(encoded, 10)
		if !ok || value.String() != encoded || value.Sign() < 0 || value.Cmp(modulus) >= 0 {
			return nil, fmt.Errorf("noncanonical field element at index %d", index)
		}
		out[index] = value
	}
	return out, nil
}

func decodedProof(wire proof) (bn254witness.Proof, error) {
	a, err := fieldElements(wire.A, 2, fp.Modulus())
	if err != nil {
		return bn254witness.Proof{}, err
	}
	b, err := fieldElements(wire.B, 4, fp.Modulus())
	if err != nil {
		return bn254witness.Proof{}, err
	}
	c, err := fieldElements(wire.C, 2, fp.Modulus())
	if err != nil {
		return bn254witness.Proof{}, err
	}
	return bn254witness.Proof{A: [2]*big.Int(a), B: [4]*big.Int(b), C: [2]*big.Int(c)}, nil
}

// These are independently chosen fixture contexts. No statement commitment
// is taken from the proof witness or a purported spending transaction.
func fixtureDigest(public []*big.Int) [32]byte {
	var encoded [arity * 32]byte
	for index, scalar := range public {
		slot := encoded[index*32 : (index+1)*32]
		scalar.FillBytes(slot)
		for i, j := 0, len(slot)-1; i < j; i, j = i+1, j-1 {
			slot[i], slot[j] = slot[j], slot[i]
		}
	}
	return sha256.Sum256(encoded[:])
}

func emitFixtureContextGate(emit func(codegen.StackOp), allowed [2][32]byte) {
	op := func(code string) { emit(codegen.StackOp{Op: "opcode", Code: code}) }
	number := func(value int64) {
		emit(codegen.StackOp{Op: "push", Value: codegen.PushValue{Kind: "bigint", BigInt: big.NewInt(value)}})
	}
	digest := func(value [32]byte) {
		emit(codegen.StackOp{Op: "push", Value: codegen.PushValue{Kind: "bytes", Bytes: value[:]}})
	}

	// Consume the upstream success marker and require exactly five scalars.
	op("OP_VERIFY")
	op("OP_DEPTH")
	number(arity)
	op("OP_NUMEQUALVERIFY")

	// The upstream preamble checks 0 <= s < r. Check the original byte
	// encoding as well, then serialize each scalar unsigned at width 32.
	for i := 0; i < arity; i++ {
		op("OP_DUP")
		op("OP_DUP")
		op("OP_BIN2NUM")
		op("OP_EQUALVERIFY")
		number(32)
		op("OP_NUM2BIN")
		op("OP_TOALTSTACK")
	}
	op("OP_FROMALTSTACK")
	for i := 1; i < arity; i++ {
		op("OP_FROMALTSTACK")
		op("OP_CAT")
	}
	op("OP_SHA256")
	op("OP_DUP")
	digest(allowed[0])
	op("OP_EQUAL")
	op("OP_SWAP")
	digest(allowed[1])
	op("OP_EQUAL")
	op("OP_BOOLOR")
}

func emitProgram(ops []codegen.StackOp) (*script.Script, error) {
	result, err := codegen.Emit([]codegen.StackMethod{{Name: "fixture", Ops: ops}})
	if err != nil {
		return nil, err
	}
	return script.NewFromHex(result.ScriptHex)
}

func verifyFixtures(input request) error {
	if len(input.Cases) != 2 || input.Cases[0].Name != "wrap" || input.Cases[1].Name != "other" {
		return fmt.Errorf("expected the two published normal fixtures in order")
	}
	config, err := compiler.LoadGroth16WAConfigForTests(input.VK)
	if err != nil {
		return err
	}
	if config.HasPinnedPublicInputs() || len(config.IC) != arity+1 {
		return fmt.Errorf("expected an unpinned five-input VK")
	}
	vk, err := bn254witness.LoadSP1VKFromFile(input.VK)
	if err != nil {
		return err
	}

	var public [2][]*big.Int
	var allowed [2][32]byte
	for index, fixture := range input.Cases {
		public[index], err = fieldElements(fixture.Public, arity, fr.Modulus())
		if err != nil {
			return err
		}
		allowed[index] = fixtureDigest(public[index])
	}
	if allowed[0] == allowed[1] {
		return fmt.Errorf("the fixture contexts must differ")
	}

	var ops []codegen.StackOp
	emit := func(op codegen.StackOp) { ops = append(ops, op) }
	codegen.EmitGroth16VerifierWitnessAssistedWithMSM(emit, config)
	emitFixtureContextGate(emit, allowed)
	program, err := emitProgram(ops)
	if err != nil {
		return err
	}

	cases := make(map[string]string)
	for index, fixture := range input.Cases {
		proof, err := decodedProof(fixture.Proof)
		if err != nil {
			return err
		}
		witness, err := bn254witness.BuildFromProofWithInputs(vk, proof, public[index])
		if err != nil {
			return err
		}
		unlock, err := emitProgram(witness.ToStackOps())
		if err != nil {
			return err
		}
		engine := interpreter.NewEngine()
		if err := engine.Execute(
			interpreter.WithScripts(program, unlock),
			interpreter.WithAfterGenesis(),
			interpreter.WithAfterChronicle(),
			interpreter.WithForkID(),
		); err != nil {
			return fmt.Errorf("%s proof rejected by the offline interpreter: %w", fixture.Name, err)
		}
		cases[fixture.Name] = "passed"
	}

	digest := sha256.Sum256(*program)
	return json.NewEncoder(os.Stdout).Encode(map[string]any{
		"fixture_script_bytes":          len(*program),
		"fixture_script_sha256":         hex.EncodeToString(digest[:]),
		"runtime_msm_and_pairing":       cases,
		"single_offline_fixture_script": "passed",
		"transaction_binding":           "not_run",
		"chain_consensus":               "not_run",
		"seal_only_continuation":        "not_run",
		"performance":                   "not_measured",
	})
}

func main() {
	var input request
	in := json.NewDecoder(os.Stdin)
	in.DisallowUnknownFields()
	if err := in.Decode(&input); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	if err := verifyFixtures(input); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
