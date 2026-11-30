package phase1bridge

import (
	"fmt"
	"io"
	"runtime"
	"sync"

	curve "github.com/consensys/gnark-crypto/ecc/bls12-381"
)

// The caller owns the destination and discards it on error. A single reader
// advances the hash/file stream in order. Workers decode into disjoint slices.
func decodeG1Batch(r io.Reader, points []curve.G1Affine) error {
	return decodeBatch(r, points, 96, g1)
}

func decodeG2Batch(r io.Reader, points []curve.G2Affine) error {
	return decodeBatch(r, points, 192, g2)
}

const batchPoints = 1024

func decodeBatch[T any](r io.Reader, points []T, width int, decode func([]byte, *T) error) error {
	if len(points) == 0 {
		return nil
	}
	maxWorkers := runtime.GOMAXPROCS(0)
	raw := make([]byte, min(batchPoints, len(points))*width)
	for start := 0; start < len(points); start += batchPoints {
		count := min(batchPoints, len(points)-start)
		n, readErr := io.ReadFull(r, raw[:count*width])
		complete := n / width
		workers := min(maxWorkers, (complete+31)/32)
		run := func(first, last int) error {
			for i := first; i < last; i++ {
				if err := decode(raw[i*width:(i+1)*width], &points[start+i]); err != nil {
					return fmt.Errorf("point %d: %w", start+i, err)
				}
			}
			return nil
		}
		if workers <= 1 {
			if err := run(0, complete); err != nil {
				return err
			}
		} else {
			errs := make([]error, workers)
			var wg sync.WaitGroup
			for worker := range workers {
				wg.Go(func() {
					errs[worker] = run(worker*complete/workers, (worker+1)*complete/workers)
				})
			}
			wg.Wait()
			for _, err := range errs {
				if err != nil {
					return err
				}
			}
		}
		if readErr != nil {
			return fmt.Errorf("point %d: %w", start+complete, readErr)
		}
	}
	return nil
}
