package main

import (
	"fmt"
	"math/bits"
	"os"
	"runtime/debug"
	"strconv"
	"testing"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/std/algebra/emulated/sw_bls12381"
	"github.com/consensys/gnark/std/algebra/emulated/sw_bn254"
	"github.com/consensys/gnark/std/algebra/emulated/sw_bw6761"
	"github.com/consensys/gnark/std/algebra/native/sw_bls12377"
)

func TestRecursiveVerifierSize(t *testing.T) {
	if os.Getenv("SPV_SIZE_RECURSION") == "" {
		t.Skip("opt in with SPV_SIZE_RECURSION=1")
	}
	count := 2
	if s := os.Getenv("SPV_SIZE_INPUTS"); s != "" {
		n, e := strconv.Atoi(s)
		if e != nil || n < 1 || n > 133 {
			t.Fatal("invalid SPV_SIZE_INPUTS")
		}
		count = n
	}
	for _, v := range []struct {
		name string
		a, b ecc.ID
		f    func(ecc.ID, ecc.ID, int, int, bool) (int, error)
	}{
		{"bls377-bw6761", ecc.BLS12_377, ecc.BW6_761, sizeRecursiveVerifier[sw_bls12377.ScalarField, sw_bls12377.G1Affine, sw_bls12377.G2Affine, sw_bls12377.GT]},
		{"bn254-bn254", ecc.BN254, ecc.BN254, sizeRecursiveVerifier[sw_bn254.ScalarField, sw_bn254.G1Affine, sw_bn254.G2Affine, sw_bn254.GTEl]},
		{"bls381-bls381", ecc.BLS12_381, ecc.BLS12_381, sizeRecursiveVerifier[sw_bls12381.ScalarField, sw_bls12381.G1Affine, sw_bls12381.G2Affine, sw_bls12381.GTEl]},
		{"bw6761-bn254", ecc.BW6_761, ecc.BN254, sizeRecursiveVerifier[sw_bw6761.ScalarField, sw_bw6761.G1Affine, sw_bw6761.G2Affine, sw_bw6761.GTEl]},
		{"bw6761-bw6761", ecc.BW6_761, ecc.BW6_761, sizeRecursiveVerifier[sw_bw6761.ScalarField, sw_bw6761.G1Affine, sw_bw6761.G2Affine, sw_bw6761.GTEl]},
	} {
		for _, p := range []int{1, 2} {
			t.Run(fmt.Sprintf("%s/P%d", v.name, p), func(t *testing.T) {
				defer debug.FreeOSMemory()
				commits := 1
				if os.Getenv("SPV_SIZE_NO_COMMIT") == "1" {
					commits = 0
				}
				rows, e := v.f(v.a, v.b, p, count, commits == 1)
				if e != nil {
					t.Fatal(e)
				}
				t.Logf("REC_SIZE inner=%s outer=%s parents=%d pi=%d commitments=%d constraints=%d domain_log2=%d", v.a, v.b, p, count, commits, rows, bits.Len(uint(rows-1)))
			})
		}
	}
}
