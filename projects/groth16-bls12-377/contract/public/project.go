package main

import (
	"bytes"

	abi "github.com/linzhm/4thGraph/sdk/go/contractabi"
)

type project struct{}

func (project) Recognize(r abi.Request) abi.Result {
	if !bytes.Equal(lock, r.Prevout.Lock) {
		return abi.Fail("NoMatch", "prevout lock differs from the approved verifier")
	}
	return abi.Result{Status: "Match"}
}

func (project) Prepare(r abi.Request) abi.Result {
	if r.Path != "verify" {
		return abi.Fail("UnsupportedPath", "unknown verifier spend path")
	}
	prepared, err := abi.AllPreimage(r, lock)
	if err != nil {
		return abi.Fail("CandidateMismatch", err.Error())
	}
	return abi.Result{Status: "Prepared", Prepared: prepared}
}

func (project) BuildScriptSig(r abi.Request, _ *abi.Prepared) abi.Result {
	if len(r.Authorizations) != 1 || !validPacket(r.Authorizations[0]) {
		return abi.Fail("InvalidWitnessEncoding", "expected one packet with exact arity and canonical field and scalar limbs")
	}
	witness := abi.Push(r.Authorizations[0])
	return abi.Result{Status: "Built", ScriptSig: &witness}
}

//go:wasmexport build_script_pubkey
func buildScriptPubkeyABI(length uint32) uint64 {
	return abi.BuildScriptPubkey(abi.TemplateConfig{Template: desc.Profile + "@" + desc.ID, Script: lock}, length)
}

//go:wasmexport prepare_spend
func prepareABI(length uint32) uint64 {
	return abi.Run(project{}, "prepare_spend", length)
}

//go:wasmexport recognize
func recognizeABI(length uint32) uint64 {
	return abi.Run(project{}, "recognize", length)
}

//go:wasmexport build_script_sig
func buildScriptSigABI(length uint32) uint64 {
	return abi.BuildScriptSig(project{}, length)
}
