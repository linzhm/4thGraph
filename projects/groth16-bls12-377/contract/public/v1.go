package main

import (
	"bytes"
	"encoding/json"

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

func (project) Assemble(r abi.Request, _ *abi.Prepared) abi.Result {
	if len(r.Authorizations) != 1 || !validPacket(r.Authorizations[0]) {
		return abi.Fail("InvalidWitnessEncoding", "expected one packet with exact arity and canonical field and scalar limbs")
	}
	witness := abi.Push(r.Authorizations[0])
	return abi.Result{Status: "Assembled", Unlock: &witness}
}

//go:wasmexport build_lock
func buildLockABI(length uint32) uint64 {
	config, err := json.Marshal(abi.TemplateConfig{Template: desc.Profile + "@" + desc.ID, Script: lock})
	if err != nil {
		return abi.EncodeResult(abi.Fail("InvalidTemplate", "invalid embedded verifier template"))
	}
	return abi.BuildLock(config, length)
}

//go:wasmexport prepare_spend
func prepareABI(length uint32) uint64 {
	return abi.Run(project{}, "prepare_spend", length)
}

//go:wasmexport recognize
func recognizeABI(length uint32) uint64 {
	return abi.Run(project{}, "recognize", length)
}

//go:wasmexport assemble_unlock
func assembleABI(length uint32) uint64 {
	return abi.Run(project{}, "assemble_unlock", length)
}
