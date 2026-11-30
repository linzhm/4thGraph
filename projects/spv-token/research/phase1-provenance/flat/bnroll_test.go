package main

import (
	"math/big"
	"testing"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
)

type bnHashProbe struct {
	Descriptor [14]frontend.Variable
	Digest     frontend.Variable `gnark:",public"`
}

func (c *bnHashProbe) Define(api frontend.API) error {
	api.AssertIsEqual(c.Digest, bnCommit(api, bnWords(bnTokenTag, c.Descriptor[:4], c.Descriptor[4:])))
	return nil
}
func TestBNCompactOpening(t *testing.T) {
	c := bnHashProbe{}
	for i := range c.Descriptor {
		c.Descriptor[i] = 1
	}
	c.Descriptor[0] = new(big.Int).Sub(new(big.Int).Lsh(big.NewInt(1), 128), big.NewInt(1))
	c.Descriptor[10], c.Descriptor[11] = 2, 3
	d0, err := bnReceiveDigest("next", c.Descriptor, 0)
	if err != nil {
		t.Fatal(err)
	}
	c.Digest = d0
	field := ecc.BN254.ScalarField()
	cs, err := frontend.Compile(field, r1cs.NewBuilder, &bnHashProbe{})
	if err != nil {
		t.Fatal(err)
	}
	w, err := frontend.NewWitness(&c, field)
	if err != nil {
		t.Fatal(err)
	}
	if err = cs.IsSolved(w); err != nil {
		t.Fatalf("native/circuit MiMC differ: %v", err)
	}
	m0, _ := bnReceiveDigest("mint", c.Descriptor, 0)
	m1, _ := bnReceiveDigest("mint", c.Descriptor, 1)
	if m0.Cmp(m1) == 0 || m0.Cmp(d0) == 0 || m1.Cmp(d0) == 0 {
		t.Fatal("coupon or stage domain omitted")
	}
	c.Descriptor[6] = 0 // different selected vout, retain genuine expected digest.
	w, err = frontend.NewWitness(&c, field)
	if err != nil {
		t.Fatal(err)
	}
	if cs.IsSolved(w) == nil {
		t.Fatal("accepted wrong vout")
	}
	c.Descriptor[6] = new(big.Int).Lsh(big.NewInt(1), 32)
	if _, err = bnReceiveDigest("next", c.Descriptor, 0); err == nil {
		t.Fatal("noncanonical vout")
	}
}
