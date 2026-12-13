//go:build wasip1

// Project wallet module for P-384 ForkID and Chronicle payments.
package main

import (
	"bytes"
	"crypto/ecdsa"
	"crypto/elliptic"
	_ "embed"
	"encoding/asn1"
	"encoding/json"
	"math/big"

	abi "github.com/linzhm/4thGraph/sdk/go/contractabi"
)

//go:embed lock-template.json
var compiledTemplate []byte

//go:embed template.script
var compiledScript abi.Bytes

type paymentPath struct {
	Mode            uint32 `json:"mode"`
	ScriptOffset    int    `json:"script_code_offset"`
	CompanionOffset *int   `json:"companion_script_code_offset"`
	Chronicle       bool   `json:"requires_chronicle"`
}

var template struct {
	abi.TemplateConfig
	Paths map[string]paymentPath `json:"paths"`
}
var curve = elliptic.P384()

const (
	scalarBytes = 48
	keyBytes    = 1 + 2*scalarBytes
	ownerName   = "owner_hash160"
)

func init() {
	if err := json.Unmarshal(compiledTemplate, &template); err != nil {
		panic(err)
	}
	template.Script = compiledScript
	if len(template.Slots) != 1 || template.Slots[0].Name != ownerName || template.Slots[0].Length != 20 {
		panic("invalid compiled P-384 owner slot")
	}
}

type project struct{}

func (project) Recognize(r abi.Request) abi.Result {
	slot := template.Slots[0]
	start, end := slot.Offset, slot.Offset+slot.Length
	lock := r.Prevout.Lock
	if len(lock) != len(template.Script) ||
		!bytes.Equal(lock[:start], template.Script[:start]) || !bytes.Equal(lock[end:], template.Script[end:]) {
		return abi.Fail("NoMatch", "unknown lock template")
	}
	x, _ := elliptic.Unmarshal(curve, r.Pubkey)
	if x == nil {
		return abi.Fail("MissingContext", "expected a local uncompressed P-384 public key")
	}
	owner := lock[start:end]
	if !bytes.Equal(abi.Hash160(r.Pubkey), owner) {
		return abi.Fail("NotOwned", "local key does not own the lock")
	}
	return abi.Result{Status: "Match", Parameters: owner}
}

func (project) Prepare(r abi.Request) abi.Result {
	path, ok := template.Paths[r.Path]
	if !ok {
		return abi.Fail("UnsupportedPath", "unknown P-384 signing path")
	}
	if path.Chronicle && !r.ChronicleActive {
		return abi.Fail("MissingContext", "Chronicle authorization requires an active spend context")
	}
	if len(r.Transaction.Outputs) == 0 {
		return abi.Fail("CandidateMismatch", "payment requires outputs")
	}
	var companionCode abi.Bytes
	if path.CompanionOffset != nil {
		companionCode = template.Script[*path.CompanionOffset:]
	}
	p, err := abi.SpendPreimage(r, template.Script[path.ScriptOffset:], companionCode, path.Mode)
	if err != nil {
		return abi.Fail("CandidateMismatch", err.Error())
	}
	// With the fixed-r PUSHTX binding, n-r is the only 32-byte digest
	// that makes the generated CHECKSIG signature's s zero.
	if bytes.Equal(p.Digest, degenerateDigest) {
		return abi.Fail("CandidateMismatch", "degenerate binding digest")
	}
	return abi.Result{Status: "Prepared", Prepared: p}
}

var degenerateDigest = func() []byte {
	n, _ := new(big.Int).SetString("fffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141", 16)
	r, _ := new(big.Int).SetString("79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798", 16)
	return n.Sub(n, r).Bytes()
}()

func (project) BuildScriptSig(r abi.Request, p *abi.Prepared) abi.Result {
	if len(r.Authorizations) != 1 {
		return abi.Fail("InvalidAuthorization", "expected one DER P-384 signature")
	}
	x, y := elliptic.Unmarshal(curve, r.Pubkey)
	key := ecdsa.PublicKey{Curve: curve, X: x, Y: y}
	der := r.Authorizations[0]
	if !ecdsa.VerifyASN1(&key, p.Digest, der) {
		return abi.Fail("InvalidAuthorization", "invalid DER signature for prepared digest")
	}
	var signature struct{ R, S *big.Int }
	if rest, err := asn1.Unmarshal(der, &signature); err != nil || len(rest) != 0 {
		return abi.Fail("InvalidAuthorization", "invalid DER signature")
	}
	payload := make([]byte, keyBytes+2*scalarBytes)
	copy(payload, r.Pubkey)
	signature.R.FillBytes(payload[keyBytes : keyBytes+scalarBytes])
	inverse := payload[keyBytes+scalarBytes:]
	order := curve.Params().N
	w := new(big.Int).ModInverse(signature.S, order)
	complement := new(big.Int).Sub(order, w)
	if complement.Cmp(w) < 0 {
		w = complement
	}
	w.FillBytes(inverse)
	for left, right := 0, len(inverse)-1; left < right; left, right = left+1, right-1 {
		inverse[left], inverse[right] = inverse[right], inverse[left]
	}
	witness := append(abi.Push(p.Preimage), abi.Push(payload)...)
	selector := byte(0)
	if p.Companion {
		selector = 0x51
	}
	witness = append(witness, selector)
	return abi.Result{Status: "Built", ScriptSig: &witness}
}

//go:wasmexport recognize
func recognize(n uint32) uint64 { return abi.Run(project{}, "recognize", n) }

//go:wasmexport prepare_spend
func prepare(n uint32) uint64 { return abi.Run(project{}, "prepare_spend", n) }

//go:wasmexport build_script_sig
func buildScriptSig(n uint32) uint64 { return abi.BuildScriptSig(project{}, n) }

//go:wasmexport build_script_pubkey
func buildScriptPubkey(n uint32) uint64 { return abi.BuildScriptPubkey(template.TemplateConfig, n) }

func main() {}
