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

const prefixSize = 96
const maxMoney = 2_100_000_000_000_000

type project struct {
	Close      uint32    `json:"close_height"`
	Expiry     uint32    `json:"expiry_height"`
	Credential uint64    `json:"credential_amount"`
	Lease      uint64    `json:"lease_amount"`
	Payout     abi.Bytes `json:"payout_hash"`
	LeaseCode  abi.Bytes `json:"lease_code"`
	Code       []byte    `json:"-"`
}

func load() project {
	var p project
	template := abi.TemplateConfig{Script: templateScript}
	raw, err := hex.DecodeString(compiledPolicy)
	if err != nil || json.Unmarshal(raw, &p) != nil ||
		json.Unmarshal(templateJSON, &template) != nil || len(template.Script) <= prefixSize {
		panic("invalid paired auction policy")
	}
	p.Code = template.Script[prefixSize:]
	return p
}

func (p project) state(lock []byte) ([]byte, bool) {
	if len(lock) != prefixSize+len(p.Code) || lock[0] != 0x4c || lock[1] != 93 ||
		lock[95] != 0xab || lock[2] > 1 || !bytes.Equal(lock[prefixSize:], p.Code) {
		return nil, false
	}
	state := lock[2:95]
	amount := price(state)
	return state, amount > 0 && amount <= maxMoney-p.Credential
}

func price(state []byte) uint64 { return binary.LittleEndian.Uint64(state[85:93]) }

func p2pkh(hash []byte) []byte {
	return append(append([]byte{0x76, 0xa9, 20}, hash...), 0x88, 0xac)
}

func matches(out abi.Output, amount uint64, lock []byte) bool {
	return out.Amount == amount && bytes.Equal(out.Lock, lock)
}

func sibling(outpoint []byte, role byte) []byte {
	return append(append([]byte(nil), outpoint[:32]...), role, 0, 0, 0)
}

func (p project) Recognize(r abi.Request) abi.Result {
	state, ok := p.state(r.Prevout.Lock)
	if !ok || !bytes.Equal(r.Prevout.Outpoint, sibling(r.Prevout.Outpoint, state[0])) {
		return abi.Fail("NoMatch", "prevout does not match a paired output")
	}
	want := p.Credential
	if state[0] == 1 {
		want = price(state)
	}
	if *r.Prevout.Amount != want {
		return abi.Fail("NoMatch", "prevout amount does not match its role")
	}
	return abi.Result{Status: "Match", Parameters: state}
}

func (p project) checkBid(t abi.Tx, old []byte) bool {
	if len(t.Inputs) != 3 || t.Locktime != 0 || len(t.Inputs[2].Outpoint) != 36 ||
		bytes.Equal(t.Inputs[2].Outpoint, t.Inputs[0].Outpoint) ||
		bytes.Equal(t.Inputs[2].Outpoint, t.Inputs[1].Outpoint) {
		return false
	}
	credential, okC := p.state(t.Outputs[0].Lock)
	escrow, okA := p.state(t.Outputs[1].Lock)
	return okC && okA && credential[0] == 0 && escrow[0] == 1 &&
		bytes.Equal(credential[1:], escrow[1:]) && bytes.Equal(old[1:33], escrow[1:33]) &&
		price(escrow)*10 >= price(old)*11 &&
		t.Outputs[0].Amount == p.Credential && t.Outputs[1].Amount == price(escrow) &&
		matches(t.Outputs[2], price(old), p2pkh(old[33:53]))
}

func (p project) checkSettle(t abi.Tx, old []byte) bool {
	if len(t.Inputs) != 2 || t.Locktime != p.Close ||
		t.Inputs[0].Sequence != 0xfffffffe || t.Inputs[1].Sequence != 0xfffffffe {
		return false
	}
	if len(p.LeaseCode) != 0 {
		if len(t.Outputs) != 2 {
			return false
		}
		state := binary.LittleEndian.AppendUint32(append([]byte(nil), old[1:85]...), p.Expiry)
		lock := append(append(abi.Push(state), 0xab), p.LeaseCode...)
		return matches(t.Outputs[0], p.Lease, lock) && matches(t.Outputs[1], price(old), p2pkh(p.Payout))
	}
	if len(t.Outputs) != 3 {
		return false
	}
	marker := append([]byte{0, 0x6a, 73, 'Y', 'N', 'S', 'P', 1}, old[1:33]...)
	marker = binary.LittleEndian.AppendUint32(append(marker, old[53:85]...), p.Expiry)
	return matches(t.Outputs[0], p.Lease, p2pkh(old[33:53])) &&
		matches(t.Outputs[1], price(old), p2pkh(p.Payout)) && matches(t.Outputs[2], 0, marker)
}

func (p project) Prepare(r abi.Request) abi.Result {
	t := r.Transaction
	state := r.Prevout.Lock[2:95]
	if t.Version != 2 || r.Index != int(state[0]) || len(t.Inputs) < 2 ||
		!bytes.Equal(t.Inputs[0].Outpoint, sibling(r.Prevout.Outpoint, 0)) ||
		!bytes.Equal(t.Inputs[1].Outpoint, sibling(r.Prevout.Outpoint, 1)) {
		return abi.Fail("InvalidCandidate", "expected exact ordered paired inputs")
	}
	for _, in := range t.Inputs {
		if len(in.Script) != 0 {
			return abi.Fail("InvalidCandidate", "prepare every input against the same unsigned transaction")
		}
	}
	switch r.Path {
	case "bid":
		if len(t.Outputs) != 3 || !p.checkBid(t, state) {
			return abi.Fail("InvalidSuccessor", "invalid bid, pair, or refund")
		}
	case "settle":
		if !p.checkSettle(t, state) {
			return abi.Fail("InvalidSuccessor", "invalid settlement window or ordered delivery")
		}
	default:
		return abi.Fail("UnsupportedPath", "expected bid or settle")
	}
	prepared, err := abi.AllPreimage(r, p.Code)
	if err != nil {
		return abi.Fail("CandidateMismatch", err.Error())
	}
	return abi.Result{Status: "Prepared", Prepared: prepared}
}

func (p project) BuildScriptSig(r abi.Request, prepared *abi.Prepared) abi.Result {
	if len(r.Authorizations) != 0 {
		return abi.Fail("InvalidAuthorization", "paired covenant inputs take no wallet signatures")
	}
	var funding, next []byte
	if r.Path == "bid" {
		funding = r.Transaction.Inputs[2].Outpoint
		next = r.Transaction.Outputs[1].Lock[35:95]
	} else {
		next = p.LeaseCode
	}
	witness := append(abi.Push(funding), abi.Push(next)...)
	witness = append(witness, abi.Push(prepared.Preimage)...)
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
	template := abi.TemplateConfig{Script: templateScript}
	if json.Unmarshal(templateJSON, &template) != nil {
		return abi.EncodeResult(abi.Fail("InvalidTemplate", "invalid template metadata"))
	}
	return abi.BuildScriptPubkey(template, length)
}

func main() {}
