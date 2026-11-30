package phase1bridge

import (
	"fmt"
	"math/big"
	"runtime"

	"github.com/consensys/gnark-crypto/ecc"
	curve "github.com/consensys/gnark-crypto/ecc/bls12-381"
	"github.com/consensys/gnark-crypto/ecc/bls12-381/fr"
	phase "github.com/consensys/gnark/backend/groth16/bls12-381/mpcsetup"
)

// RootStep returns j such that gnark's root = ffjavascript's root^j.
// ffjavascript chooses the smallest quadratic non-residue of Fr (5 here).
func RootStep(n int) (int, error) {
	if n < 2 || n&(n-1) != 0 || n > 1<<23 {
		return 0, fmt.Errorf("unsupported domain")
	}
	q := fr.Modulus()
	exponent := new(big.Int).Sub(q, big.NewInt(1))
	exponent.Quo(exponent, big.NewInt(int64(n)))
	var base, ff fr.Element
	base.SetUint64(5)
	ff.Exp(base, exponent)
	want, err := fr.Generator(uint64(n))
	if err != nil {
		return 0, err
	}
	// At P23 this scalar-only search fits in memory independent of n.
	v := fr.One()
	for i := 0; i < n; i++ {
		if v.Equal(&want) {
			if i%2 != 1 {
				return 0, fmt.Errorf("nonprimitive root mapping")
			}
			return i, nil
		}
		v.Mul(&v, &ff)
	}
	return 0, fmt.Errorf("BLS12-381 root mapping was not found")
}

func permute[T any](x []T, k int) {
	seen := make([]bool, len(x))
	mask := len(x) - 1
	for i := range x {
		if seen[i] {
			continue
		}
		saved := x[i]
		at := i
		for {
			seen[at] = true
			next := (at * k) & mask
			if next == i {
				x[at] = saved
				break
			}
			x[at] = x[next]
			at = next
		}
	}
}
func sum1(acc *curve.G1Affine, points []curve.G1Affine, scalars []fr.Element) error {
	var p curve.G1Affine
	if _, err := p.MultiExp(points, scalars, ecc.MultiExpConfig{NbTasks: runtime.GOMAXPROCS(0)}); err != nil {
		return err
	}
	acc.Add(acc, &p)
	return nil
}
func sum2(acc *curve.G2Affine, points []curve.G2Affine, scalars []fr.Element) error {
	var p curve.G2Affine
	if _, err := p.MultiExp(points, scalars, ecc.MultiExpConfig{NbTasks: runtime.GOMAXPROCS(0)}); err != nil {
		return err
	}
	acc.Add(acc, &p)
	return nil
}

// OrderAndCheck reorders all four imported tables and verifies each is the
// inverse DFT of its matching monomial basis. Reading all tables and pinning the
// entire file precedes the random challenge. For erroneous fixed tables the
// polynomial identity has collision probability at most (n-1)/(r-n-1) per check.
func OrderAndCheck(p *Prepared, c *phase.SrsCommons) (int, error) {
	n := len(p.Tau1)
	if n < 2 || len(p.Tau2) != n || len(p.Alpha1) != n || len(p.Beta1) != n || len(c.G1.Tau) != 2*n-1 || len(c.G1.AlphaTau) != n || len(c.G1.BetaTau) != n || len(c.G2.Tau) != n {
		return 0, fmt.Errorf("incompatible basis widths")
	}
	k, err := RootStep(n)
	if err != nil {
		return 0, err
	}
	permute(p.Tau1, k)
	permute(p.Tau2, k)
	permute(p.Alpha1, k)
	permute(p.Beta1, k)
	omega, err := fr.Generator(uint64(n))
	if err != nil {
		return 0, err
	}
	omega.Inverse(&omega)
	var r, rN fr.Element
	power := big.NewInt(int64(n))
	for {
		if _, err = r.SetRandom(); err != nil {
			return 0, err
		}
		rN.Exp(r, power)
		if !r.IsZero() && !rN.IsOne() {
			break
		}
	}
	one := fr.One()
	var num, t fr.Element
	t.SetUint64(uint64(n))
	t.Inverse(&t)
	num.Sub(&one, &rN).Mul(&num, &t)
	rp, w := one, one
	var a, b [3]curve.G1Affine
	var a2, b2 curve.G2Affine
	for begin := 0; begin < n; begin += 8192 {
		end := min(begin+8192, n)
		weights := make([]fr.Element, end-begin)
		den := make([]fr.Element, len(weights))
		for j := range weights {
			weights[j] = rp
			rp.Mul(&rp, &r)
			den[j].Mul(&r, &w)
			den[j].Sub(&one, &den[j])
			w.Mul(&w, &omega)
		}
		coeff := fr.BatchInvert(den)
		for j := range coeff {
			coeff[j].Mul(&coeff[j], &num)
		}
		for i, v := range [][]curve.G1Affine{p.Tau1, p.Alpha1, p.Beta1} {
			if err = sum1(&a[i], v[begin:end], weights); err != nil {
				return 0, err
			}
		}
		for i, v := range [][]curve.G1Affine{c.G1.Tau, c.G1.AlphaTau, c.G1.BetaTau} {
			if err = sum1(&b[i], v[begin:end], coeff); err != nil {
				return 0, err
			}
		}
		if err = sum2(&a2, p.Tau2[begin:end], weights); err != nil {
			return 0, err
		}
		if err = sum2(&b2, c.G2.Tau[begin:end], coeff); err != nil {
			return 0, err
		}
	}
	for i := range a {
		if !a[i].Equal(&b[i]) {
			return 0, fmt.Errorf("prepared G1 family %d fails IFFT consistency", i)
		}
	}
	if !a2.Equal(&b2) {
		return 0, fmt.Errorf("prepared G2 family fails IFFT consistency")
	}
	return k, nil
}

// Check each geometric monomial sequence with an independent random evaluation.
// Chunked MSM bounds extra storage even when the snapshot contains 2^23 powers.
func checkMonomial(c *phase.SrsCommons) error {
	gen1, gen2 := c.G1.Tau[0], c.G2.Tau[0]
	var negG1 curve.G1Affine
	negG1.Neg(&gen1)
	ok, err := curve.PairingCheck([]curve.G1Affine{c.G1.BetaTau[0], negG1}, []curve.G2Affine{gen2, c.G2.Beta})
	if err != nil || !ok {
		return fmt.Errorf("inconsistent beta bases")
	}
	for _, v := range [][]curve.G1Affine{c.G1.Tau, c.G1.AlphaTau, c.G1.BetaTau} {
		var a, b curve.G1Affine
		err := powers(len(v)-1, func(i, j int, r []fr.Element) error {
			if err := sum1(&a, v[i:j], r); err != nil {
				return err
			}
			return sum1(&b, v[i+1:j+1], r)
		})
		if err != nil {
			return err
		}
		b.Neg(&b)
		ok, err := curve.PairingCheck([]curve.G1Affine{a, b}, []curve.G2Affine{c.G2.Tau[1], gen2})
		if err != nil || !ok {
			return fmt.Errorf("inconsistent G1 tau progression")
		}
	}
	var a, b curve.G2Affine
	err = powers(len(c.G2.Tau)-1, func(i, j int, r []fr.Element) error {
		if err := sum2(&a, c.G2.Tau[i:j], r); err != nil {
			return err
		}
		return sum2(&b, c.G2.Tau[i+1:j+1], r)
	})
	if err != nil {
		return err
	}
	ok, err = curve.PairingCheck([]curve.G1Affine{c.G1.Tau[1], negG1}, []curve.G2Affine{a, b})
	if err != nil || !ok {
		return fmt.Errorf("inconsistent G2 tau progression")
	}
	return nil
}
func powers(n int, apply func(i, j int, w []fr.Element) error) error {
	var r fr.Element
	for r.IsZero() {
		if _, err := r.SetRandom(); err != nil {
			return err
		}
	}
	rp := fr.One()
	for i := 0; i < n; i += 8192 {
		j := min(i+8192, n)
		v := make([]fr.Element, j-i)
		for k := range v {
			v[k] = rp
			rp.Mul(&rp, &r)
		}
		if err := apply(i, j, v); err != nil {
			return err
		}
	}
	return nil
}
