// Command reward-srs sizes the fixed positive-payment circuit without a setup or prover.
package main

import (
	"fmt"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/backend/plonk"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/scs"
	"github.com/consensys/gnark/std/hash/sha2"
	"github.com/consensys/gnark/std/math/uints"
)

type V = frontend.Variable

// Pub holds total, pot and the two little-endian 128-bit halves of each SHA-256.
type Circuit struct {
	Table, Payments []uints.U8
	Pub             [6]V `gnark:",public"`
}

func (c *Circuit) Define(a frontend.API) error {
	b, e := uints.NewBytes(a)
	if e != nil {
		return e
	}
	little := func(x []uints.U8) V {
		var v V = 0
		for j := len(x) - 1; j >= 0; j-- {
			v = a.Add(a.Mul(256, v), b.Value(x[j]))
		}
		return v
	}
	const max = 2100000000000000 - 22000
	t, p := c.Pub[0], c.Pub[1]
	bounded := func(v V) { a.ToBinary(v, 64) }
	bounded(t)
	bounded(p)
	bounded(a.Sub(max, p))
	for j, x := range [][]uints.U8{c.Table, c.Payments} {
		h, e := sha2.New(a)
		if e != nil {
			return e
		}
		h.Write(x)
		s := h.Sum()
		a.AssertIsEqual(little(s[:16]), c.Pub[2+2*j])
		a.AssertIsEqual(little(s[16:]), c.Pub[3+2*j])
	}
	var prefix, paid V = 0, 0
	for i := 0; i < len(c.Table)/28; i++ {
		row, out := c.Table[i*28:(i+1)*28], c.Payments[i*34:(i+1)*34]
		for j, v := range []byte{25, 118, 169, 20} {
			a.AssertIsEqual(b.Value(out[8+j]), v)
		}
		for j := 0; j < 20; j++ {
			a.AssertIsEqual(b.Value(row[j]), b.Value(out[j+12]))
		}
		a.AssertIsEqual(b.Value(out[32]), 136)
		a.AssertIsEqual(b.Value(out[33]), 172)
		w, m := little(row[20:]), little(out[:8])
		a.AssertIsDifferent(w, 0)
		bounded(a.Sub(max, w))
		a.AssertIsDifferent(m, 0)
		prefix = a.Add(prefix, w)
		paid = a.Add(paid, m)
		// The remainder proves the cumulative payout is the floor.
		r := a.Sub(a.Mul(p, prefix), a.Mul(t, paid))
		bounded(r)
		bounded(a.Sub(t, r, 1))
	}
	a.AssertIsEqual(prefix, t)
	a.AssertIsEqual(paid, p)
	return nil
}

func main() {
	fmt.Println("rows constraints public monomial_G1 lagrange_G1")
	for _, n := range []int{7, 31} {
		c, e := frontend.Compile(ecc.BLS12_381.ScalarField(), scs.NewBuilder, &Circuit{Table: make([]uints.U8, n*28), Payments: make([]uints.U8, n*34)})
		if e != nil {
			panic(e)
		}
		x, y := plonk.SRSSize(c)
		fmt.Println(n, c.GetNbConstraints(), c.GetNbPublicVariables(), x, y)
	}
}
