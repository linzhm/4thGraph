//go:build wasip1

// Command conformance is an inert OP_RETURN example for the standard guest ABI.
package main

import abi "github.com/linzhm/4thGraph/sdk/go/contractabi"

type project struct{}

func (project) Recognize(r abi.Request) abi.Result {
	lock := r.Prevout.Lock
	if *r.Prevout.Amount == 0 && len(lock) == 4 && lock[0] == 0x6a && lock[1] == 2 {
		return abi.Result{Status: "Match", Parameters: lock[2:]}
	}
	return abi.Result{Status: "NoMatch"}
}

func (project) Prepare(abi.Request) abi.Result {
	return abi.Fail("UnsupportedPath", "template package has no spend paths")
}

func (project) BuildScriptSig(abi.Request, *abi.Prepared) abi.Result {
	return abi.Fail("UnsupportedPath", "template package has no spend paths")
}

//go:wasmexport recognize
func recognize(n uint32) uint64 { return abi.Run(project{}, "recognize", n) }

//go:wasmexport prepare_spend
func prepareSpend(n uint32) uint64 { return abi.Run(project{}, "prepare_spend", n) }

//go:wasmexport build_script_sig
func buildScriptSig(n uint32) uint64 { return abi.BuildScriptSig(project{}, n) }

//go:wasmexport build_script_pubkey
func buildScriptPubkey(n uint32) uint64 {
	return abi.BuildScriptPubkey(abi.TemplateConfig{
		Template: "sdk-abi-fixture@1.0.0", Script: abi.Bytes{0x6a, 2, 0, 0},
		Slots: []abi.TemplateSlot{{Name: "tag", Offset: 2, Length: 2}},
	}, n)
}

func main() {}
