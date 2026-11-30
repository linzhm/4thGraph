package main

import (
	"crypto/sha256"
	"fmt"
	"testing"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	"github.com/consensys/gnark/std/hash/sha2"
	"github.com/consensys/gnark/std/math/uints"
)

type shaVector struct {
	Input    []frontend.Variable
	Expected [32]frontend.Variable `gnark:",public"`
	Double   bool                  `gnark:"-"`
}

func (v *shaVector) Define(api frontend.API) error {
	var result []frontend.Variable
	if v.Double {
		result = digest256(api, v.Input)
	} else {
		result = singleSHA256(api, v.Input)
	}
	for i := range result {
		api.AssertIsEqual(result[i], v.Expected[i])
	}
	return nil
}

func TestHashBytes(t *testing.T) {
	// Both sides of a padding-block boundary, exact block edge, and transaction sizes.
	for _, size := range []int{1, 55, 56, 64, 252, 608} {
		for _, double := range []bool{false, true} {
			t.Run(fmt.Sprintf("%d/double=%v", size, double), func(t *testing.T) {
				c := shaVector{Input: make([]frontend.Variable, size), Double: double}
				field := ecc.BLS12_381.ScalarField()
				cs, err := frontend.Compile(field, r1cs.NewBuilder, &c)
				if err != nil {
					t.Fatal(err)
				}
				b := make([]byte, size)
				for i := range b {
					b[i] = byte(1 + i*17)
					c.Input[i] = b[i]
				}
				d := sha256.Sum256(b)
				if double {
					d = sha256.Sum256(d[:])
				}
				for i, v := range d {
					c.Expected[i] = v
				}
				check := func(wantOK bool) {
					t.Helper()
					w, err := frontend.NewWitness(&c, field)
					if err != nil {
						t.Fatal(err)
					}
					if err = cs.IsSolved(w); (err == nil) != wantOK {
						t.Fatalf("accepted=%t, expected %t: %v", err == nil, wantOK, err)
					}
				}
				check(true)
				c.Expected[0] = d[0] ^ 1
				check(false)
				c.Expected[0] = d[0]
				c.Input[0] = 257
				check(false)
				t.Logf("R1CS rows = %d", cs.GetNbConstraints())
			})
		}
	}
}

// lookupProbe retains the upstream byte-table alternative as a sizing control.
// It is never selected by either receipt circuit.
type lookupProbe struct{ shaVector }

func (v *lookupProbe) Define(api frontend.API) error {
	bytes, err := uints.NewBytes(api)
	if err != nil {
		return err
	}
	in := make([]uints.U8, len(v.Input))
	for i, x := range v.Input {
		in[i] = bytes.ValueOf(x)
	}
	for round := 0; round < 2; round++ {
		h, err := sha2.New(api)
		if err != nil {
			return err
		}
		h.Write(in)
		in = h.Sum()
	}
	for i, x := range v.Expected {
		api.AssertIsEqual(in[i].Val, x)
	}
	return nil
}

func TestHashLookupControl(t *testing.T) {
	for _, size := range []int{252, 608} {
		p := lookupProbe{shaVector: shaVector{Input: make([]frontend.Variable, size)}}
		cs, err := frontend.Compile(ecc.BLS12_381.ScalarField(), r1cs.NewBuilder, &p)
		if err != nil {
			t.Fatal(err)
		}
		t.Logf("SHA256d(%d) lookup R1CS rows = %d (compile only)", size, cs.GetNbConstraints())
	}
}
