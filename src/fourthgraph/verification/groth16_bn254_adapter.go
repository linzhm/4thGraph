// Bridges 4thGraph to the pinned Rúnar BN254 Script emitter and witness builder.
package main

import (
	"encoding/json"
	"fmt"
	"math/big"
	"os"

	"github.com/icellan/runar/compilers/go/codegen"
	"github.com/icellan/runar/compilers/go/compiler"
	"github.com/icellan/runar/packages/runar-go/bn254witness"
)

type request struct {
	VK               string
	Public           []string
	CompactStatement bool
	CompactSubgroup  string
	ModuloThreshold  int
	ForthPlan        *codegen.CompactForthPlan
	RuntimeClaim     bool
	Proof            *struct {
		A []string
		B []string
		C []string
	}
}

func integers(values []string, size int) ([]*big.Int, error) {
	if len(values) != size {
		return nil, fmt.Errorf("expected %d values, got %d", size, len(values))
	}
	result := make([]*big.Int, size)
	for i, value := range values {
		n, ok := new(big.Int).SetString(value, 10)
		if !ok || n.Sign() < 0 || n.String() != value {
			return nil, fmt.Errorf("invalid decimal at index %d", i)
		}
		result[i] = n
	}
	return result, nil
}

func run() error {
	var req request
	if err := json.NewDecoder(os.Stdin).Decode(&req); err != nil {
		return err
	}
	if req.RuntimeClaim && (req.CompactStatement || req.ForthPlan != nil) {
		return fmt.Errorf("runtime claim uses the full pairing witness")
	}
	if req.RuntimeClaim && req.Proof == nil {
		if len(req.Public) != 0 {
			return fmt.Errorf("runtime claim takes a verification key and compile-time pins")
		}
		fragment, err := compiler.CompileGroth16RuntimeClaim(req.VK)
		if err != nil {
			return err
		}
		return json.NewEncoder(os.Stdout).Encode(fragment)
	}
	pub, err := integers(req.Public, 5)
	if err != nil {
		return err
	}
	if req.Proof == nil {
		artifact, err := compiler.CompileGroth16WA(req.VK, compiler.Groth16WAOpts{
			PublicInputs: pub, CompactStatement: req.CompactStatement, CompactSubgroup: req.CompactSubgroup,
			ModuloThreshold: req.ModuloThreshold, ForthPlan: req.ForthPlan,
		})
		if err != nil {
			return err
		}
		return json.NewEncoder(os.Stdout).Encode(artifact.Script)
	}
	vk, err := bn254witness.LoadSP1VKFromFile(req.VK)
	if err != nil {
		return err
	}
	a, err := integers(req.Proof.A, 2)
	if err != nil {
		return err
	}
	b, err := integers(req.Proof.B, 4)
	if err != nil {
		return err
	}
	c, err := integers(req.Proof.C, 2)
	if err != nil {
		return err
	}
	proof := bn254witness.Proof{A: [2]*big.Int(a), B: [4]*big.Int(b), C: [2]*big.Int(c)}
	witness, err := bn254witness.BuildFromProofWithInputs(vk, proof, pub)
	if err != nil {
		return err
	}
	ops := witness.ToStackOps()
	if req.RuntimeClaim {
		const residueSlots, proofSlots, prepareSlots, subgroupSlots = 25, 8, 2, 390
		publicStart := 1 + len(witness.MillerGradients) + residueSlots
		if len(witness.ProofBSubgroupGradients) != subgroupSlots ||
			len(ops) != publicStart+len(pub)+prepareSlots+subgroupSlots+proofSlots {
			return fmt.Errorf("unexpected Rúnar witness layout")
		}
		// The caller's Script inserts the claim halves before the MSM.
		ops = append(ops[:publicStart+2], ops[publicStart+4:]...)
	}
	if req.CompactStatement {
		const residueSlots, statementSlots, proofSlots = 25, 7, 8
		millerEnd := 1 + len(witness.MillerGradients)
		if len(witness.MillerGradients)%6 != 0 ||
			len(ops) != millerEnd+residueSlots+statementSlots+len(witness.ProofBSubgroupGradients)+proofSlots {
			return fmt.Errorf("unexpected Rúnar witness layout")
		}
		compact := []codegen.StackOp{ops[0]} // Field modulus.
		for i := 1; i < millerEnd; i += 6 {
			compact = append(compact, ops[i:i+2]...) // Only proof.B has witness slopes.
		}
		compact = append(compact, ops[millerEnd:millerEnd+residueSlots]...)
		if req.CompactSubgroup == "affine" {
			compact = append(compact, ops[millerEnd+residueSlots+statementSlots:len(ops)-proofSlots]...)
		}
		ops = append(compact, ops[len(ops)-proofSlots:]...)
	}
	encoded, err := codegen.Emit([]codegen.StackMethod{{Name: "witness", Ops: ops}})
	if err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(encoded.ScriptHex)
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
