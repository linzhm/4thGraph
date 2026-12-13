//go:build wasip1

package main

import (
	"bytes"
	_ "embed"

	abi "github.com/linzhm/4thGraph/sdk/go/contractabi"
)

//go:embed template.script
var lock abi.Bytes

//go:embed template-id.txt
var templateID string

//go:embed public-input.bin
var publicInput abi.Bytes

const (
	profile     = "halo2-pasta-ipa-v1"
	path        = "verify"
	packetBytes = 1152
)

type project struct{}

func (project) Recognize(r abi.Request) abi.Result {
	if !bytes.Equal(r.Prevout.Lock, lock) {
		return abi.Fail("NoMatch", "prevout lock differs from the fixed public statement")
	}
	return abi.Result{Status: "Match", Parameters: publicInput}
}

func (project) Prepare(r abi.Request) abi.Result {
	if r.Path != path {
		return abi.Fail("UnsupportedPath", "expected verify path")
	}
	prepared, err := abi.AllPreimage(r, lock)
	if err != nil {
		return abi.Fail("CandidateMismatch", err.Error())
	}
	return abi.Result{Status: "Prepared", Prepared: prepared}
}

func (project) BuildScriptSig(r abi.Request, _ *abi.Prepared) abi.Result {
	if len(r.Authorizations) != 1 || len(r.Authorizations[0]) != packetBytes {
		return abi.Fail("InvalidWitnessEncoding", "expected one 1152-byte Halo2 Pasta IPA packet")
	}
	// The complete lock verifies the packet against its fixed public input.
	unlock := abi.Push(r.Authorizations[0])
	return abi.Result{Status: "Built", ScriptSig: &unlock}
}

//go:wasmexport build_script_pubkey
func buildScriptPubkey(length uint32) uint64 {
	return abi.BuildScriptPubkey(abi.TemplateConfig{Template: profile + "@" + templateID, Script: lock}, length)
}

//go:wasmexport recognize
func recognize(length uint32) uint64 { return abi.Run(project{}, "recognize", length) }

//go:wasmexport prepare_spend
func prepareSpend(length uint32) uint64 { return abi.Run(project{}, "prepare_spend", length) }

//go:wasmexport build_script_sig
func buildScriptSig(length uint32) uint64 { return abi.BuildScriptSig(project{}, length) }

func main() {}
