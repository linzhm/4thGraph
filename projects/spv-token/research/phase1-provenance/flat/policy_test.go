package main

import (
	"testing"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
)

type policyExample struct {
	Form string `gnark:"-"`
	N    []frontend.Variable
	A, B []frontend.Variable
}

func (c *policyExample) Define(api frontend.API) error {
	n := c.N
	switch c.Form {
	case "coupon":
		return checkCoupon(api, c.A, n[0], c.B)
	case "mint":
		return checkMint(api, n[0], n[1], n[2])
	case "two":
		return checkTransferTwo(api, n[0], n[1], n[2], n[3], n[4], n[5], n[6], n[7])
	case "one":
		return checkTransferOne(api, n[0], n[1], n[2], n[3], n[4], n[5])
	}
	panic("unknown test shape")
}

func TestForthPolicyR1CS(t *testing.T) {
	field := ecc.BLS12_381.ScalarField()
	type nums = []frontend.Variable
	max := "18446744073709551615"
	// The vectors are inert assignments, with no serialized transactions.
	type vector struct {
		n      nums
		accept bool
	}
	cases := map[string][]vector{
		"coupon": {
			{nums{0}, true}, {nums{1}, true}, {nums{2}, false},
		},
		"mint": {
			{nums{30, 30, 0}, true}, {nums{40, 40, 0}, true},
			{nums{30, 29, 0}, false}, {nums{40, 40, 1}, false},
			{nums{0, 0, 0}, false},
		},
		"two": {
			{nums{30, 40, 25, 45, 0, 0, 1, 1}, true},
			{nums{max, 1, 1, max, 0, 2, 3, 3}, true},
			{nums{1, max, max, 1, 3, 2, 4, 4}, true},
			{nums{30, 40, 25, 44, 0, 0, 1, 1}, false},
			{nums{30, 40, 25, 45, 0, 0, 1, 2}, false},
			{nums{30, 40, 25, 45, 4294967295, 0, 0, 0}, false},
		},
		"one": {
			{nums{45, 44, 1, 1, 2, 2}, true},
			{nums{45, 45, 0, 1, 2, 2}, false},
			{nums{45, 44, 1, 4294967295, 0, 0}, false},
			{nums{"18446744073709551616", max, 1, 1, 2, 2}, false},
		},
	}
	for _, form := range []string{"coupon", "mint", "two", "one"} {
		t.Run(form, func(t *testing.T) {
			vs := cases[form]
			c := &policyExample{Form: form, N: make(nums, len(vs[0].n))}
			if form == "coupon" {
				c.A, c.B = make(nums, 32), make(nums, 32)
			}
			cs, err := frontend.Compile(field, r1cs.NewBuilder, c)
			if err != nil {
				t.Fatal(err)
			}
			t.Logf("%d R1CS constraints", cs.GetNbConstraints())
			for i := range c.A {
				c.A[i], c.B[i] = i, i
			}
			check := func(accept bool) {
				t.Helper()
				w, err := frontend.NewWitness(c, field)
				if err != nil {
					t.Fatal(err)
				}
				if solved := cs.IsSolved(w) == nil; solved != accept {
					t.Fatalf("values %v: solver=%v, expected %v", c.N, solved, accept)
				}
			}
			for _, v := range vs {
				c.N = v.n
				check(v.accept)
			}
			if form == "coupon" {
				c.N = nums{0}
				c.B[31] = 30
				check(false)
				c.A[31], c.B[31] = 256, 256
				check(false)
			}
		})
	}
}
