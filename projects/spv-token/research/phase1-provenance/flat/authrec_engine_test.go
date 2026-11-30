//go:build authengine

package main

import (
	"os"
	"testing"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/test"
)

// Evaluates the actual successor relation on the private parent history proof
// and signed local proof. This checks witness arithmetic with gnark's engine.
// It emits no R1CS and no proof, so it can also diagnose a route above the gate.
func TestSignedNextArithmetic(t *testing.T) {
	shape := approvedNextExample(t)
	var options []test.TestEngineOption
	if os.Getenv("AUTH_ENGINE_CONSTANTS") == "1" {
		options = append(options, test.SetAllVariablesAsConstants())
	}
	if err := test.IsSolved(shape, shape, ecc.BW6_761.ScalarField(), options...); err != nil {
		t.Fatal(err)
	}
}
