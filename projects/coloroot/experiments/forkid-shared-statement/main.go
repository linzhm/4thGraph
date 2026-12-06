// Isolated interpreter experiment. The frame comes from the offline host.
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"math/big"
	"os"
	"runtime"
	"slices"

	"github.com/bsv-blockchain/go-sdk/script"
	"github.com/bsv-blockchain/go-sdk/script/interpreter"
	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/backend/groth16"
	bn254 "github.com/consensys/gnark/backend/groth16/bn254"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	"github.com/consensys/gnark/logger"
	"github.com/icellan/runar/compilers/go/codegen"
	"github.com/icellan/runar/packages/runar-go/bn254witness"
)

const frameSize = 104

// Five fixed-width little-endian integers, each at most 168 bits.
var widths = [...]int{21, 21, 21, 21, 20}

type frameCircuit struct {
	Public [len(widths)]frontend.Variable `gnark:",public"`
	Frame  [frameSize]frontend.Variable
}

func (c *frameCircuit) Define(api frontend.API) error {
	// The fixture fixes nVersion=2 and nLockTime=0.
	for i, expected := range []int{2, 0, 0, 0} {
		api.AssertIsEqual(c.Frame[i], expected)
		api.AssertIsEqual(c.Frame[frameSize-4+i], 0)
	}
	offset := 0
	for i, width := range widths {
		var limb frontend.Variable = 0
		for j := width - 1; j >= 0; j-- {
			value := c.Frame[offset+j]
			api.ToBinary(value, 8)
			limb = api.Add(api.Mul(limb, 256), value)
		}
		api.AssertIsEqual(c.Public[i], limb)
		offset += width
	}
	return nil
}

func assignment(frame []byte) (frameCircuit, []*big.Int) {
	var out frameCircuit
	for i, b := range frame {
		out.Frame[i] = b
	}
	public := make([]*big.Int, len(widths))
	offset := 0
	for i, width := range widths {
		limb := slices.Clone(frame[offset : offset+width])
		slices.Reverse(limb)
		public[i] = new(big.Int).SetBytes(limb)
		out.Public[i] = public[i]
		offset += width
	}
	return out, public
}

func opcode(name string) codegen.StackOp {
	return codegen.StackOp{Op: "opcode", Code: name}
}

func pushInt(value int) codegen.StackOp {
	return codegen.StackOp{Op: "push", Value: codegen.PushValue{Kind: "bigint", BigInt: big.NewInt(int64(value))}}
}

func pushBytes(value []byte) codegen.StackOp {
	return codegen.StackOp{Op: "push", Value: codegen.PushValue{Kind: "bytes", Bytes: value}}
}

func compileScript(ops []codegen.StackOp) (*script.Script, error) {
	out, err := codegen.Emit([]codegen.StackMethod{{Name: "fixture", Ops: ops}})
	if err != nil {
		return nil, err
	}
	return script.NewFromHex(out.ScriptHex)
}

func fixtureScript(vk bn254witness.VerifyingKey) (*script.Script, error) {
	if err := vk.Validate(); err != nil {
		return nil, err
	}
	if len(vk.IC) != len(widths)+1 {
		return nil, fmt.Errorf("wrong key arity")
	}
	miller, err := bn254witness.PrecomputeAlphaNegBeta(vk.AlphaG1, vk.BetaNegG2)
	if err != nil {
		return nil, err
	}
	// Strict modular reduction and no pinned public inputs, as in #355.
	cfg := codegen.Groth16Config{AlphaNegBetaFp12: miller, GammaNegG2: vk.GammaNegG2, DeltaNegG2: vk.DeltaNegG2}
	for i, p := range vk.IC {
		cfg.IC[i] = *p
	}
	ops := []codegen.StackOp{opcode("OP_SIZE"), pushInt(frameSize), opcode("OP_NUMEQUALVERIFY"), opcode("OP_TOALTSTACK")}
	codegen.EmitGroth16VerifierWitnessAssistedWithMSM(func(op codegen.StackOp) { ops = append(ops, op) }, cfg)
	ops = append(ops, opcode("OP_VERIFY"), opcode("OP_DEPTH"), pushInt(len(widths)), opcode("OP_NUMEQUALVERIFY"))
	// The emitter leaves the last public scalar on top. Rebuild exact fixed-width
	// wire bytes using one extra ScriptNum sign byte and require that byte be zero.
	for i := len(widths) - 1; i >= 0; i-- {
		width := widths[i]
		ops = append(ops, opcode("OP_DUP"), opcode("OP_DUP"), opcode("OP_BIN2NUM"), opcode("OP_EQUALVERIFY"))
		ops = append(ops, pushInt(width+1), opcode("OP_NUM2BIN"), pushInt(width), opcode("OP_SPLIT"),
			pushBytes([]byte{0}), opcode("OP_EQUALVERIFY"), opcode("OP_TOALTSTACK"))
	}
	ops = append(ops, opcode("OP_FROMALTSTACK"))
	for i := 1; i < len(widths); i++ {
		ops = append(ops, opcode("OP_FROMALTSTACK"), opcode("OP_CAT"))
	}
	ops = append(ops, opcode("OP_FROMALTSTACK"), opcode("OP_EQUAL"))
	return compileScript(ops)
}

type proofArchive struct {
	VK     string   `json:"vk_hex"`
	Proofs []string `json:"proof_hex"`
}
type request struct {
	Frames  []string      `json:"frames"`
	Archive *proofArchive `json:"proof_archive,omitempty"`
}

func encode(value io.WriterTo) (string, error) {
	var output bytes.Buffer
	if _, err := value.WriteTo(&output); err != nil {
		return "", err
	}
	return hex.EncodeToString(output.Bytes()), nil
}

func decode(encoded string, dst io.ReaderFrom) error {
	wire, err := hex.DecodeString(encoded)
	if err != nil {
		return err
	}
	input := bytes.NewReader(wire)
	if _, err := dst.ReadFrom(input); err != nil {
		return err
	}
	if input.Len() != 0 {
		return fmt.Errorf("unexpected trailing key/proof bytes")
	}
	return nil
}

func run(input request) error {
	if len(input.Frames) != 2 || input.Frames[0] == input.Frames[1] {
		return fmt.Errorf("expected two distinct fixture frames")
	}
	if input.Archive != nil && len(input.Archive.Proofs) != len(input.Frames) {
		return fmt.Errorf("expected exactly one archived proof per fixture")
	}

	curve := ecc.BN254
	ccs, err := frontend.Compile(curve.ScalarField(), r1cs.NewBuilder, &frameCircuit{})
	if err != nil {
		return err
	}
	archive := proofArchive{}
	var pk groth16.ProvingKey
	vk := new(bn254.VerifyingKey)
	mode := "archived_proofs"
	if input.Archive == nil {
		var generated groth16.VerifyingKey
		pk, generated, err = groth16.Setup(ccs)
		if err != nil {
			return err
		}
		vk = generated.(*bn254.VerifyingKey)
		mode = "fresh_test_setup_and_proofs"
	} else if err := decode(input.Archive.VK, vk); err != nil {
		return err
	}
	if len(vk.CommitmentKeys) != 0 {
		return fmt.Errorf("this fixture uses plain Groth16 without auxiliary commitments")
	}
	archive.VK, err = encode(vk)
	if err != nil {
		return err
	}

	runarVK := bn254witness.NewVerifyingKeyFromPositive(vk.G1.Alpha, vk.G2.Beta, vk.G2.Gamma, vk.G2.Delta, vk.G1.K)
	program, err := fixtureScript(runarVK)
	if err != nil {
		return err
	}
	rows := make([]map[string]any, len(input.Frames))
	for i, encoded := range input.Frames {
		frame, err := hex.DecodeString(encoded)
		if err != nil || len(frame) != frameSize {
			return fmt.Errorf("fixture %d: expected %d hex-encoded frame bytes", i, frameSize)
		}
		values, publics := assignment(frame)
		witness, err := frontend.NewWitness(&values, curve.ScalarField())
		if err != nil {
			return err
		}
		publicWitness, err := witness.Public()
		if err != nil {
			return err
		}

		proof := new(bn254.Proof)
		if input.Archive == nil {
			generated, err := groth16.Prove(ccs, pk, witness)
			if err != nil {
				return err
			}
			proof = generated.(*bn254.Proof)
		} else if err := decode(input.Archive.Proofs[i], proof); err != nil {
			return err
		}

		if err := groth16.Verify(proof, vk, publicWitness); err != nil {
			return fmt.Errorf("fixture %d: gnark verify: %w", i, err)
		}
		proofHex, err := encode(proof)
		if err != nil {
			return err
		}
		archive.Proofs = append(archive.Proofs, proofHex)
		runarProof := bn254witness.GnarkProofToWitnessInputs(proof.Ar, proof.Bs, proof.Krs)
		witnessBundle, err := bn254witness.BuildFromProofWithInputs(runarVK, runarProof, publics)
		if err != nil {
			return err
		}
		unlock, err := compileScript(append(witnessBundle.ToStackOps(), pushBytes(frame)))
		if err != nil {
			return err
		}
		if err := interpreter.NewEngine().Execute(interpreter.WithScripts(program, unlock),
			interpreter.WithAfterGenesis(), interpreter.WithAfterChronicle(), interpreter.WithForkID()); err != nil {
			return fmt.Errorf("fixture %d: interpreter: %w", i, err)
		}
		publicStrings := make([]string, len(publics))
		for j, value := range publics {
			publicStrings[j] = value.String()
		}
		rows[i] = map[string]any{"gnark_verify": "passed", "script_verify": "passed", "public_decimals": publicStrings}
	}
	vkBytes, err := hex.DecodeString(archive.VK)
	if err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(map[string]any{
		"mode": mode, "curve": "BN254", "go_version": runtime.Version(), "constraints": ccs.GetNbConstraints(),
		"script_bytes": len(*program), "script_sha256": fmt.Sprintf("%x", sha256.Sum256(*program)),
		"vk_sha256": fmt.Sprintf("%x", sha256.Sum256(vkBytes)), "proof_archive": archive, "cases": rows,
	})
}

func main() {
	logger.SetOutput(os.Stderr)
	var input request
	decoder := json.NewDecoder(os.Stdin)
	decoder.DisallowUnknownFields()
	err := decoder.Decode(&input)
	if err == nil {
		err = run(input)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
