//go:build wasip1

package main

import (
	"bytes"
	_ "embed"
	"encoding/json"

	abi "github.com/linzhm/4thGraph/sdk/go/contractabi"
)

//go:embed template.script
var lock abi.Bytes

//go:embed template-id.txt
var templateID string

const (
	profile           = "groth16-bls12-381-four-input-cofactor-test-v1"
	proofPacketBytes  = (20 + 4 + 2) * 48 // Proof and residue, cofactor preimages, folded VK.
	publicPacketBytes = 4 * 16            // Four ordered unsigned LE128 scalars.
)

type project struct{}

func (project) Recognize(r abi.Request) abi.Result {
	if !bytes.Equal(lock, r.Prevout.Lock) {
		return abi.Fail("NoMatch", "prevout lock differs from the pinned verifier")
	}
	return abi.Result{Status: "Match"}
}

func (project) Prepare(r abi.Request) abi.Result {
	if r.Path != "verify" {
		return abi.Fail("UnsupportedPath", "expected verify path")
	}
	prepared, err := abi.AllPreimage(r, lock)
	if err != nil {
		return abi.Fail("CandidateMismatch", err.Error())
	}
	return abi.Result{Status: "Prepared", Prepared: prepared}
}

func (project) Assemble(r abi.Request, _ *abi.Prepared) abi.Result {
	if len(r.Authorizations) != 1 || len(r.Authorizations[0]) != proofPacketBytes+publicPacketBytes {
		return abi.Fail("InvalidWitnessEncoding", "expected one cofactor proof packet followed by four LE128 public inputs")
	}
	// The existing Script checks proof fields, auxiliary data and the pairing
	// equation. The reactor binds the candidate and encodes the two pushes.
	packet := r.Authorizations[0]
	unlock := append(abi.Push(packet[:proofPacketBytes]), abi.Push(packet[proofPacketBytes:])...)
	return abi.Result{Status: "Assembled", Unlock: &unlock}
}

//go:wasmexport build_lock
func buildLock(length uint32) uint64 {
	config, err := json.Marshal(abi.TemplateConfig{Template: profile + "@" + templateID, Script: lock})
	if err != nil {
		return abi.EncodeResult(abi.Fail("InvalidTemplate", "invalid embedded verifier template"))
	}
	return abi.BuildLock(config, length)
}

//go:wasmexport recognize
func recognize(length uint32) uint64 { return abi.Run(project{}, "recognize", length) }

//go:wasmexport prepare_spend
func prepare(length uint32) uint64 { return abi.Run(project{}, "prepare_spend", length) }

//go:wasmexport assemble_unlock
func assemble(length uint32) uint64 { return abi.Run(project{}, "assemble_unlock", length) }

func main() {}
