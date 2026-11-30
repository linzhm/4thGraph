// Command cost samples Phase 2 group operations on the pinned full R1CS.
// Its estimates separate the four group FFTs from the actual matrix terms.
package main

import (
	"crypto/sha256"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"math/big"
	"math/bits"
	"os"
	"runtime"
	"syscall"

	curve "github.com/consensys/gnark-crypto/ecc/bls12-381"
	"github.com/consensys/gnark-crypto/ecc/bls12-381/fr"
	"github.com/consensys/gnark/constraint"
	cs "github.com/consensys/gnark/constraint/bls12-381"
)

// The same special coefficient IDs have dedicated code paths in
// gnark's BLS12-381 mpcsetup.Phase2.Initialize.
func scalarCostG1(acc, point *curve.G1Affine, id int, c *cs.R1CS) {
	switch id {
	case constraint.CoeffIdZero:
		return
	case constraint.CoeffIdOne:
		acc.Add(acc, point)
	case constraint.CoeffIdMinusOne:
		acc.Sub(acc, point)
	case constraint.CoeffIdTwo:
		acc.Add(acc, point).Add(acc, point)
	default:
		var scalar big.Int
		var tmp curve.G1Affine
		c.Coefficients[id].BigInt(&scalar)
		tmp.ScalarMultiplication(point, &scalar)
		acc.Add(acc, &tmp)
	}
}

func scalarCostG2(acc, point *curve.G2Affine, id int, c *cs.R1CS) {
	switch id {
	case constraint.CoeffIdZero:
		return
	case constraint.CoeffIdOne:
		acc.Add(acc, point)
	case constraint.CoeffIdMinusOne:
		acc.Sub(acc, point)
	case constraint.CoeffIdTwo:
		acc.Add(acc, point).Add(acc, point)
	default:
		var scalar big.Int
		var tmp curve.G2Affine
		c.Coefficients[id].BigInt(&scalar)
		tmp.ScalarMultiplication(point, &scalar)
		acc.Add(acc, &tmp)
	}
}

func cpu() float64 {
	var u syscall.Rusage
	if err := syscall.Getrusage(syscall.RUSAGE_SELF, &u); err != nil {
		panic(err)
	}
	return float64(u.Utime.Nano()+u.Stime.Nano()) / 1e9
}

func perOp(trials int, f func(i int)) float64 {
	start := cpu()
	for i := range trials {
		f(i)
	}
	return (cpu() - start) / float64(trials)
}

func systematicSample(weights []uint64, count int) ([]int, uint64) {
	var total uint64
	for _, w := range weights {
		total += w
	}
	out := make([]int, count)
	id := 0
	sum := weights[0]
	for i := range out {
		rank := uint64(2*i+1) * total / uint64(2*count)
		for sum <= rank {
			id++
			sum += weights[id]
		}
		out[i] = id
	}
	return out, total
}

func run(path, pin string) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	h := sha256.New()
	c := new(cs.R1CS)
	if _, err = c.ReadFrom(io.TeeReader(f, h)); err != nil {
		return err
	}
	if fmt.Sprintf("%x", h.Sum(nil)) != pin {
		return fmt.Errorf("R1CS digest mismatch")
	}
	one, two := make([]uint64, len(c.Coefficients)), make([]uint64, len(c.Coefficients))
	it := c.GetR1CIterator()
	for row := it.Next(); row != nil; row = it.Next() {
		for _, t := range row.L {
			one[t.CoeffID()] += 2
		}
		for _, t := range row.R {
			one[t.CoeffID()] += 2
			two[t.CoeffID()]++
		}
		for _, t := range row.O {
			one[t.CoeffID()]++
		}
	}
	const trials = 8192
	samples1, total1 := systematicSample(one, trials)
	samples2, total2 := systematicSample(two, trials)
	_, _, g1, g2 := curve.Generators()
	p1, p2 := g1, g2
	u1 := perOp(trials, func(i int) { scalarCostG1(&p1, &g1, samples1[i], c) })
	u2 := perOp(trials, func(i int) { scalarCostG2(&p2, &g2, samples2[i], c) })
	logN := bits.Len(uint(c.GetNbConstraints() - 1))
	n := uint64(1) << logN
	omega, err := fr.Generator(n)
	if err != nil {
		return err
	}
	// Root powers visited by each stage. Sample every stage equally because
	// each layer contributes exactly N/2 butterflies.
	var roots []big.Int
	for i := range trials {
		stage := uint(i % logN)
		width := n >> stage
		var twiddle fr.Element
		// Constant deterministic sampling of the nontrivial index range.
		k := uint64(i) * 0x9e3779b97f4a7c15
		exponent := new(big.Int).SetUint64((k % (width / 2)) << stage)
		twiddle.Exp(omega, exponent)
		var repr big.Int
		twiddle.BigInt(&repr)
		roots = append(roots, repr)
	}
	a1, b1 := g1, p1
	a2, b2 := g2, p2
	fft1 := perOp(trials, func(i int) {
		old := a1
		a1.Add(&a1, &b1)
		b1.Sub(&old, &b1)
		if !roots[i].IsUint64() || roots[i].Uint64() != 1 {
			b1.ScalarMultiplication(&b1, &roots[i])
		}
	})
	fft2 := perOp(trials, func(i int) {
		old := a2
		a2.Add(&a2, &b2)
		b2.Sub(&old, &b2)
		if !roots[i].IsUint64() || roots[i].Uint64() != 1 {
			b2.ScalarMultiplication(&b2, &roots[i])
		}
	})
	var scale, inv fr.Element
	scale.SetUint64(n)
	inv.Inverse(&scale)
	var scalar big.Int
	inv.BigInt(&scalar)
	scale1 := perOp(256, func(int) { p1.ScalarMultiplication(&p1, &scalar) })
	scale2 := perOp(256, func(int) { p2.ScalarMultiplication(&p2, &scalar) })
	runtime.KeepAlive(p1)
	runtime.KeepAlive(p2)
	butterflies := n * uint64(logN) / 2
	fftCPU := float64(butterflies)*(3*fft1+fft2) + float64(n)*(3*scale1+scale2)
	termCPU := float64(total1)*u1 + float64(total2)*u2
	return json.NewEncoder(os.Stdout).Encode(map[string]any{
		"r1cs_sha256": pin, "domain": n, "rows": c.GetNbConstraints(), "sample_operations": trials,
		"scalar_weighted_g1_visits": total1, "scalar_weighted_g2_visits": total2, "g1_term_cpu_ns": u1 * 1e9, "g2_term_cpu_ns": u2 * 1e9,
		"butterflies_per_transform": butterflies, "g1_butterfly_mean_cpu_ns": fft1 * 1e9, "g2_butterfly_mean_cpu_ns": fft2 * 1e9,
		"g1_scale_cpu_ns": scale1 * 1e9, "g2_scale_cpu_ns": scale2 * 1e9,
		"estimated_single_initialization_ffts_cpu_hours": fftCPU / 3600, "estimated_single_initialization_matrix_cpu_hours": termCPU / 3600,
		"estimate_excludes": "final key arrays, hashing, copies and runtime overhead; no P23 setup",
	})
}
func main() {
	r := flag.String("r1cs", "", "serialized gnark BLS12-381 R1CS")
	pin := flag.String("sha256", "", "approved R1CS fingerprint")
	flag.Parse()
	if err := run(*r, *pin); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
