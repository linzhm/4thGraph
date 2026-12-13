//go:build wasip1

package main

import (
	"bytes"
	_ "embed"
	"encoding/json"
	"math/big"

	abi "github.com/linzhm/4thGraph/sdk/go/contractabi"
)

//go:embed template.script
var templateScript abi.Bytes

//go:embed lock-template.json
var templateJSON []byte

const (
	templateID     = "coloroot-cr03@0.1.4"
	holderOffset   = 105
	holderLength   = 33
	holderEnd      = holderOffset + holderLength
	maxTokenAmount = 10_000
)

var secp256k1Prime, _ = new(big.Int).SetString("fffffffffffffffffffffffffffffffffffffffffffffffffffffffefffffc2f", 16)

func validHolder(key abi.Bytes) bool {
	if len(key) != holderLength || (key[0] != 0x02 && key[0] != 0x03) {
		return false
	}
	x := new(big.Int).SetBytes(key[1:])
	if x.Cmp(secp256k1Prime) >= 0 {
		return false
	}
	// A nonzero root and its negation represent both compressed parities.
	rhs := new(big.Int).Mul(x, x)
	rhs.Mul(rhs, x).Add(rhs, big.NewInt(7)).Mod(rhs, secp256k1Prime)
	y := new(big.Int).ModSqrt(rhs, secp256k1Prime)
	return y != nil && (y.Sign() != 0 || key[0] == 0x02)
}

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

// Recognize checks the approved script, holder point and colored amount.
func (project) Recognize(r abi.Request) abi.Result {
	config, ok := loadTemplate()
	if !ok {
		return abi.Fail("InvalidTemplate", "invalid CR03 template configuration")
	}
	if amount := r.Prevout.Amount; amount == nil || *amount == 0 || *amount > maxTokenAmount {
		return abi.Result{Status: "NoMatch"}
	}
	lock := r.Prevout.Lock
	if len(lock) != len(config.Script) || !bytes.Equal(lock[:holderOffset], config.Script[:holderOffset]) ||
		!bytes.Equal(lock[holderEnd:], config.Script[holderEnd:]) {
		return abi.Result{Status: "NoMatch"}
	}
	holder := lock[holderOffset:holderEnd]
	if !validHolder(holder) {
		return abi.Result{Status: "NoMatch"}
	}
	return abi.Result{Status: "Match", Parameters: holder}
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
	var request struct {
		Template string               `json:"template"`
		Params   map[string]abi.Bytes `json:"params"`
	}
	if !abi.DecodeRequest(n, &request) {
		return abi.EncodeResult(abi.Fail("InvalidRequest", "invalid JSON request"))
	}
	if request.Template == templateID && !validHolder(request.Params["holder"]) {
		return abi.EncodeResult(abi.Fail("InvalidParameters", "holder must encode a compressed secp256k1 point"))
	}
	return abi.BuildScriptPubkey(config, n)
}

func main() {}
