//go:build wasip1

package main

import (
	"bytes"
	_ "embed"
	"encoding/json"

	abi "github.com/linzhm/4thGraph/sdk/go/contractabi"
)

//go:embed template.script
var templateScript abi.Bytes

//go:embed lock-template.json
var templateJSON []byte

const (
	templateID   = "coloroot-cr03@0.1.4"
	holderOffset = 105
	holderLength = 33
	holderEnd    = holderOffset + holderLength
)

func loadTemplate() (abi.TemplateConfig, bool) {
	config := abi.TemplateConfig{Script: templateScript}
	if err := json.Unmarshal(templateJSON, &config); err != nil {
		return config, false
	}
	holder := abi.TemplateSlot{Name: "holder", Offset: holderOffset, Length: holderLength}
	return config, config.Template == templateID && len(config.Slots) == 1 &&
		config.Slots[0] == holder && len(config.Script) > holderEnd
}

type project struct{}

// Recognize checks the exact approved script bytes around the holder parameter.
func (project) Recognize(r abi.Request) abi.Result {
	config, ok := loadTemplate()
	if !ok {
		return abi.Fail("InvalidTemplate", "invalid CR03 template configuration")
	}
	lock := r.Prevout.Lock
	if len(lock) != len(config.Script) || !bytes.Equal(lock[:holderOffset], config.Script[:holderOffset]) ||
		!bytes.Equal(lock[holderEnd:], config.Script[holderEnd:]) {
		return abi.Result{Status: "NoMatch"}
	}
	return abi.Result{Status: "Match", Parameters: lock[holderOffset:holderEnd]}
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
	config, ok := loadTemplate()
	if !ok {
		return abi.EncodeResult(abi.Fail("InvalidTemplate", "invalid CR03 template configuration"))
	}
	return abi.BuildScriptPubkey(config, n)
}

func main() {}
