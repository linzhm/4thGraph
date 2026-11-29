package main

import (
	"github.com/consensys/gnark-crypto/ecc"
	bls "github.com/consensys/gnark-crypto/ecc/bls12-381"
	"github.com/consensys/gnark/backend/groth16"
	native "github.com/consensys/gnark/backend/groth16/bls12-381"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
)

func blsG1(p bls.G1Affine) [3]string {
	return [3]string{p.X.String(), p.Y.String(), "1"}
}

func blsG2(p bls.G2Affine) [3][2]string {
	return [3][2]string{{p.X.A0.String(), p.X.A1.String()}, {p.Y.A0.String(), p.Y.A1.String()}, {"1", "0"}}
}

// Write a matched circuit and statement for the existing BLS12-381 verifier.
func writeComparison(dir string) {
	field := ecc.BLS12_381.ScalarField()
	circuit := must(frontend.Compile(field, r1cs.NewBuilder, &square{}))
	pk, key, err := groth16.Setup(circuit)
	if err != nil {
		panic(err)
	}
	vk := key.(*native.VerifyingKey)
	full := must(frontend.NewWitness(&square{Root: 3, Result: 9}, field))
	public := must(full.Public())
	proof := must(groth16.Prove(circuit, pk, full)).(*native.Proof)
	if err := groth16.Verify(proof, vk, public); err != nil {
		panic(err)
	}
	if len(vk.G1.K) != 2 || len(vk.CommitmentKeys) != 0 || len(proof.Commitments) != 0 {
		panic("comparison must use the same conventional Groth16 shape")
	}
	write(dir, "bls12-381-comparison", map[string]any{
		"public_input": []string{"9"},
		"verification_key": map[string]any{
			"protocol": "groth16", "curve": "bls12381", "nPublic": 1,
			"vk_alpha_1": blsG1(vk.G1.Alpha), "vk_beta_2": blsG2(vk.G2.Beta),
			"vk_gamma_2": blsG2(vk.G2.Gamma), "vk_delta_2": blsG2(vk.G2.Delta),
			"IC": [][3]string{blsG1(vk.G1.K[0]), blsG1(vk.G1.K[1])},
		},
		"proof": map[string]any{
			"protocol": "groth16", "curve": "bls12381",
			"pi_a": blsG1(proof.Ar), "pi_b": blsG2(proof.Bs), "pi_c": blsG1(proof.Krs),
		},
	})
}
