// Offline-only harness. This emits an interpreter test program, not a contract.
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math/big"
	"os"
	"runtime"
	"time"

	"github.com/bsv-blockchain/go-sdk/script"
	"github.com/bsv-blockchain/go-sdk/script/interpreter"
	"github.com/consensys/gnark-crypto/ecc/bn254/fp"
	"github.com/consensys/gnark-crypto/ecc/bn254/fr"
	"github.com/icellan/runar/compilers/go/codegen"
	"github.com/icellan/runar/compilers/go/compiler"
	"github.com/icellan/runar/packages/runar-go/bn254witness"
)

const arity = 5
const approvedScript = "e0a308e980392c1f63b1acd9dd1b35c435aa22f50f90c452cdea191f7db6aa5f"

type proof struct {
	A, B, C []string
}

type fixtureCase struct {
	Name   string
	Public []string
	Proof  proof
}

type request struct {
	VK      string
	Cases   []fixtureCase
	Samples int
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

type stageBoundary struct {
	name      string
	operation int
}

func compiledStageBytes(program *script.Script, ops []codegen.StackOp, stages []stageBoundary) (map[string]int, error) {
	counts := make(map[string]int, len(stages))
	previous := 0
	for index, stage := range stages {
		prefix := program
		if index+1 < len(stages) {
			var err error
			prefix, err = emitProgram(ops[:stages[index+1].operation])
			if err != nil {
				return nil, err
			}
		}
		if len(*prefix) < previous || !bytes.HasPrefix(*program, *prefix) {
			return nil, fmt.Errorf("compiled stage %s is not an exact program prefix", stage.name)
		}
		counts[stage.name] = len(*prefix) - previous
		previous = len(*prefix)
	}
	return counts, nil
}

func executeFixture(program, unlock *script.Script) (int64, error) {
	engine := interpreter.NewEngine()
	options := []interpreter.ExecutionOptionFunc{
		interpreter.WithScripts(program, unlock),
		interpreter.WithAfterGenesis(),
		interpreter.WithAfterChronicle(),
		interpreter.WithForkID(),
	}
	started := time.Now()
	err := engine.Execute(options...)
	return time.Since(started).Nanoseconds(), err
}

func verifyFixtures(input request) error {
	if input.Samples < 0 || input.Samples > 50 {
		return fmt.Errorf("expected at most 50 timed samples per fixture")
	}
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
	stages := []stageBoundary{{"point_and_subgroup_checks", 0}}
	mark := func(name string) { stages = append(stages, stageBoundary{name, len(ops)}) }
	codegen.EmitColorootRuntimeProfile(emit, config, mark)
	mark("fixture_context")
	emitFixtureContextGate(emit, allowed)
	program, err := emitProgram(ops)
	if err != nil {
		return err
	}

	digest := sha256.Sum256(*program)
	scriptHash := hex.EncodeToString(digest[:])
	if scriptHash != approvedScript {
		return fmt.Errorf("fixture Script differs from the approved #355 program: %s", scriptHash)
	}

	cases := make(map[string]string)
	var unlocks [2]*script.Script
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
		unlocks[index] = unlock
		if _, err := executeFixture(program, unlock); err != nil {
			return fmt.Errorf("%s proof rejected by the offline interpreter: %w", fixture.Name, err)
		}
		cases[fixture.Name] = "passed"
	}

	report := map[string]any{
		"fixture_script_bytes":          len(*program),
		"fixture_script_sha256":         scriptHash,
		"runtime_msm_and_pairing":       cases,
		"single_offline_fixture_script": "passed",
		"transaction_binding":           "not_run",
		"chain_consensus":               "not_run",
		"seal_only_continuation":        "not_run",
		"performance":                   "not_measured",
	}
	if input.Samples > 0 {
		counts, err := compiledStageBytes(program, ops, stages)
		if err != nil {
			return err
		}
		samples := make(map[string][]int64, len(input.Cases))
		for round := 0; round < input.Samples; round++ {
			for order := 0; order < len(input.Cases); order++ {
				index := (round + order) % len(input.Cases)
				name := input.Cases[index].Name
				elapsed, err := executeFixture(program, unlocks[index])
				if err != nil {
					return fmt.Errorf("%s timed execution failed: %w", name, err)
				}
				samples[name] = append(samples[name], elapsed)
			}
		}
		report["compiled_stage_bytes"] = counts
		report["offline_timing"] = map[string]any{
			"scope":                 "complete interpreter.Execute with the original fixture Script and witness",
			"order":                 "alternate the first fixture per round",
			"warmups_per_case":      1,
			"samples_per_case":      input.Samples,
			"execution_nanoseconds": samples,
			"go_version":            runtime.Version(),
			"go_os":                 runtime.GOOS,
			"go_arch":               runtime.GOARCH,
			"available_cpus":        runtime.NumCPU(),
			"gomaxprocs":            runtime.GOMAXPROCS(0),
		}
		report["performance"] = "offline_interpreter_measured"
	}
	return json.NewEncoder(os.Stdout).Encode(report)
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
