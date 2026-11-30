package main

import (
	"fmt"

	nativebw "github.com/consensys/gnark-crypto/ecc/bw6-761"
	bwkey "github.com/consensys/gnark/backend/groth16/bw6-761"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/std/algebra"
	bw "github.com/consensys/gnark/std/algebra/emulated/sw_bw6761"
)

// For a commitment-free VK the standard Groth16 equation can be expressed as
// a single four-pair product = 1. gnark's PairingCheck constrains a residue
// witness for the final exponentiation. All three proof points are checked for
// subgroup membership. Only the approved VK contributes precomputed G2 lines.
type authPairConstants struct {
	NegativeAlpha bw.G1Affine
	Beta          bw.G2Affine
	InputWindows  [][][16]bw.G1Affine
}

func authPairKey(k *bwkey.VerifyingKey) authPairConstants {
	var neg nativebw.G1Affine
	neg.Neg(&k.G1.Alpha)
	c := authPairConstants{NegativeAlpha: bw.NewG1Affine(neg), Beta: bw.NewG2AffineFixed(k.G2.Beta)}
	// Each receipt limb is exactly bounded to 128 bits. The ordinary
	// Groth16 IC sum therefore needs only 32 four-bit windows per base.
	// These tables are derived solely from the approved VK at circuit build.
	for _, base := range k.G1.K[1:] {
		windows := make([][16]bw.G1Affine, 32)
		for i := range windows {
			var product nativebw.G1Affine // canonical point at infinity
			for j := range windows[i] {
				windows[i][j] = bw.NewG1Affine(product)
				product.Add(&product, &base)
			}
			for range 4 {
				base.Double(&base)
			}
		}
		c.InputWindows = append(c.InputWindows, windows)
	}
	return c
}

func authPlainPair(api frontend.API, vk authBWVK, p authBWProof, pi []frontend.Variable, constants authPairConstants) error {
	if len(vk.CommitmentKeys) != 0 || len(p.Commitments) != 0 || len(vk.PublicAndCommitmentCommitted) != 0 || len(vk.G1.K) != len(pi)+1 {
		return fmt.Errorf("incompatible key for plain Groth16")
	}
	curve, err := algebra.GetCurve[bw.ScalarField, bw.G1Affine](api)
	if err != nil {
		return err
	}
	if len(constants.InputWindows) != len(pi) {
		return fmt.Errorf("wrong constant IC table count")
	}
	sum := &vk.G1.K[0]
	for i := range pi {
		bits := api.ToBinary(pi[i], 128)
		if len(constants.InputWindows[i]) != len(bits)/4 {
			return fmt.Errorf("wrong constant IC window count")
		}
		for j := range constants.InputWindows[i] {
			table := &constants.InputWindows[i][j]
			var rows [4]*bw.G1Affine
			for row := range rows {
				offset := 4 * row
				rows[row] = curve.Lookup2(bits[4*j], bits[4*j+1], &table[offset], &table[offset+1], &table[offset+2], &table[offset+3])
			}
			selected := curve.Lookup2(bits[4*j+2], bits[4*j+3], rows[0], rows[1], rows[2], rows[3])
			sum = curve.AddUnified(sum, selected)
		}
	}
	pairing, err := bw.NewPairing(api)
	if err != nil {
		return err
	}
	pairing.AssertIsOnG1(&p.Ar)
	pairing.AssertIsOnG1(&p.Krs)
	pairing.AssertIsOnG2(&p.Bs)
	return pairing.PairingCheck(
		[]*bw.G1Affine{sum, &p.Krs, &p.Ar, &constants.NegativeAlpha},
		[]*bw.G2Affine{&vk.G2.GammaNeg, &vk.G2.DeltaNeg, &p.Bs, &constants.Beta},
	)
}
