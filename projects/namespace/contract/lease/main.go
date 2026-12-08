//go:build wasip1

package main

import (
	"bytes"
	_ "embed"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"

	abi "github.com/linzhm/4thGraph/sdk/go/contractabi"
)

var compiledPolicy string

//go:embed lock-template.json
var templateJSON []byte

//go:embed template.script
var templateScript abi.Bytes

const (
	stateSize  = 88
	prefixSize = 91
	maxHeight  = 500_000_000
	maxMoney   = 2_100_000_000_000_000
)

type project struct {
	Bond      uint64    `json:"lease_amount"`
	Price     uint64    `json:"renewal_price"`
	Period    uint32    `json:"renewal_period"`
	Recipient abi.Bytes `json:"renewal_recipient"`
	Code      []byte    `json:"-"`
}

func load() project {
	var p project
	template := abi.TemplateConfig{Script: templateScript}
	raw, err := hex.DecodeString(compiledPolicy)
	if err != nil || json.Unmarshal(raw, &p) != nil ||
		json.Unmarshal(templateJSON, &template) != nil || len(template.Script) <= prefixSize {
		panic("invalid compiled Lease fixture policy")
	}
	p.Code = template.Script[prefixSize:]
	return p
}

func validExpiry(expiry uint32) bool { return expiry > 0 && expiry < maxHeight }

func (p project) state(lock []byte) ([]byte, bool) {
	if len(lock) != prefixSize+len(p.Code) || lock[0] != 0x4c || lock[1] != stateSize ||
		lock[prefixSize-1] != 0xab || !bytes.Equal(lock[prefixSize:], p.Code) {
		return nil, false
	}
	state := lock[2 : prefixSize-1]
	return state, validExpiry(binary.LittleEndian.Uint32(state[84:88]))
}

func p2pkhHash(lock []byte) []byte {
	if len(lock) == 25 && bytes.Equal(lock[:3], []byte{0x76, 0xa9, 0x14}) &&
		lock[23] == 0x88 && lock[24] == 0xac {
		return lock[3:23]
	}
	return nil
}

func ownerKey(pubkey []byte, ownerHash []byte) bool {
	return len(pubkey) == 33 && (pubkey[0] == 2 || pubkey[0] == 3) &&
		bytes.Equal(abi.Hash160(pubkey), ownerHash)
}

func (p project) Recognize(r abi.Request) abi.Result {
	state, ok := p.state(r.Prevout.Lock)
	if !ok || len(r.Prevout.Outpoint) != 36 || binary.LittleEndian.Uint32(r.Prevout.Outpoint[32:]) != 0 ||
		r.Prevout.Amount == nil || *r.Prevout.Amount != p.Bond {
		return abi.Fail("NoMatch", "prevout does not match the Lease fixture")
	}
	return abi.Result{Status: "Match", Parameters: state}
}

func pathMode(path string) (byte, bool) {
	switch path {
	case "update":
		return 0, true
	case "transfer":
		return 1, true
	case "renew":
		return 2, true
	default:
		return 0, false
	}
}

func (p project) transition(mode byte, old, next []byte) bool {
	if !bytes.Equal(old[:32], next[:32]) {
		return false
	}
	sameOwner := bytes.Equal(old[32:52], next[32:52])
	sameZone := bytes.Equal(old[52:84], next[52:84])
	oldExpiry := binary.LittleEndian.Uint32(old[84:88])
	nextExpiry := binary.LittleEndian.Uint32(next[84:88])
	switch mode {
	case 0:
		return sameOwner && !sameZone && oldExpiry == nextExpiry
	case 1:
		return !sameOwner && sameZone && oldExpiry == nextExpiry
	case 2:
		return sameOwner && sameZone && uint64(nextExpiry) == uint64(oldExpiry)+uint64(p.Period)
	default:
		return false
	}
}

func (p project) Prepare(r abi.Request) abi.Result {
	mode, known := pathMode(r.Path)
	if !known {
		return abi.Fail("UnsupportedPath", "expected update, transfer or renew")
	}
	t := r.Transaction
	if r.Index != 0 || t.Version != 2 || t.Locktime != 0 || len(t.Inputs) != 2 ||
		len(t.Inputs[1].Outpoint) != 36 || !bytes.Equal(t.Inputs[0].Outpoint, r.Prevout.Outpoint) ||
		bytes.Equal(t.Inputs[0].Outpoint, t.Inputs[1].Outpoint) ||
		len(t.Inputs[0].Script) != 0 || len(t.Inputs[1].Script) != 0 {
		return abi.Fail("InvalidCandidate", "expected the actual Lease and distinct funding in one unsigned transaction")
	}
	old := r.Prevout.Lock[2 : prefixSize-1]
	if !ownerKey(r.Pubkey, old[32:52]) {
		return abi.Fail("InvalidAuthorization", "expected a compressed public key for the current Lease owner")
	}
	required := 1
	if mode == 2 {
		required = 2
	}
	if len(t.Outputs) < required || len(t.Outputs) > required+1 {
		return abi.Fail("InvalidCandidate", "wrong output count")
	}
	next, ok := p.state(t.Outputs[0].Lock)
	if !ok || t.Outputs[0].Amount != p.Bond || !p.transition(mode, old, next) {
		return abi.Fail("InvalidSuccessor", "successor differs from the permitted Lease transition")
	}
	total := p.Bond
	if mode == 2 {
		payout := t.Outputs[1]
		if payout.Amount != p.Price || !bytes.Equal(p2pkhHash(payout.Lock), p.Recipient) {
			return abi.Fail("InvalidSuccessor", "renewal output must pay the fixed recipient and price")
		}
		total += p.Price
	}
	if len(t.Outputs) > required {
		change := t.Outputs[required]
		if change.Amount == 0 || change.Amount > maxMoney-total || p2pkhHash(change.Lock) == nil {
			return abi.Fail("InvalidCandidate", "change must be a positive final P2PKH output within money range")
		}
	}
	prepared, err := abi.AllPreimage(r, p.Code)
	if err != nil {
		return abi.Fail("CandidateMismatch", err.Error())
	}
	return abi.Result{Status: "Prepared", Prepared: prepared}
}

func isForkIDSignature(signature []byte) bool {
	// Check the canonical encoding here; Script verifies the signature itself.
	n := len(signature)
	if n < 9 || n > 73 || signature[n-1] != 0x41 || signature[0] != 0x30 ||
		int(signature[1]) != n-3 || signature[2] != 2 {
		return false
	}
	sTag := 4 + int(signature[3])
	if sTag <= 4 || sTag+2 >= n-1 || signature[sTag] != 2 ||
		int(signature[sTag+1]) != n-sTag-3 {
		return false
	}
	r, s := signature[4:sTag], signature[sTag+2:n-1]
	positiveDER := func(value []byte) bool {
		return value[0] < 0x80 && (len(value) == 1 || value[0] != 0 || value[1] >= 0x80)
	}
	return positiveDER(r) && positiveDER(s)
}

func (p project) BuildScriptSig(r abi.Request, prepared *abi.Prepared) abi.Result {
	if len(r.Authorizations) != 1 || !isForkIDSignature(r.Authorizations[0]) {
		return abi.Fail("InvalidAuthorization", "expected one DER signature with SIGHASH_ALL|FORKID")
	}
	mode, _ := pathMode(r.Path)
	next := r.Transaction.Outputs[0].Lock[2 : prefixSize-1]
	intent := append([]byte{mode}, next[32:]...)
	required := 1
	if mode == 2 {
		required = 2
	}
	var change []byte
	if len(r.Transaction.Outputs) > required {
		output := r.Transaction.Outputs[required]
		change = append(binary.LittleEndian.AppendUint64(nil, output.Amount), p2pkhHash(output.Lock)...)
	}
	witness := abi.Push(r.Transaction.Inputs[1].Outpoint)
	for _, item := range [][]byte{intent, change, r.Authorizations[0], r.Pubkey, prepared.Preimage} {
		witness = append(witness, abi.Push(item)...)
	}
	return abi.Result{Status: "Built", ScriptSig: &witness}
}

//go:wasmexport recognize
func recognize(length uint32) uint64 { return abi.Run(load(), "recognize", length) }

//go:wasmexport prepare_spend
func prepare(length uint32) uint64 { return abi.Run(load(), "prepare_spend", length) }

//go:wasmexport build_script_sig
func buildScriptSig(length uint32) uint64 { return abi.BuildScriptSig(load(), length) }

//go:wasmexport build_script_pubkey
func buildScriptPubkey(length uint32) uint64 {
	var request struct {
		Template string               `json:"template"`
		Params   map[string]abi.Bytes `json:"params"`
	}
	if !abi.DecodeRequest(length, &request) {
		return abi.EncodeResult(abi.Fail("InvalidRequest", "invalid lock request"))
	}
	expiry := request.Params["expiry"]
	if len(expiry) == 4 && !validExpiry(binary.LittleEndian.Uint32(expiry)) {
		return abi.EncodeResult(abi.Fail("InvalidParameters", "expiry must be a positive block height"))
	}
	template := abi.TemplateConfig{Script: templateScript}
	if json.Unmarshal(templateJSON, &template) != nil {
		return abi.EncodeResult(abi.Fail("InvalidTemplate", "invalid template metadata"))
	}
	return abi.BuildScriptPubkey(template, length)
}

func main() {}
