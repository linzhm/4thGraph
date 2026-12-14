//go:build wasip1

package main

import (
	"bytes"
	_ "embed"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"io"

	abi "github.com/linzhm/4thGraph/sdk/go/contractabi"
)

var compiledPolicy string

//go:embed template.script
var templateScript abi.Bytes

//go:embed lock-template.json
var templateJSON []byte

const (
	prefixSize     = 132
	roundEnd       = 35
	ownerEnd       = 55
	zoneEnd        = 87
	creditsEnd     = 91
	freeHashOffset = 99
	releaseAction  = 3
	maxMoney       = 2_100_000_000_000_000
	finalSeq       = 0xffffffff
)

type policy struct {
	TransferSlots abi.Bytes `json:"transfer_slots"`
	Amount        uint64    `json:"lease_amount"`
	Price         uint64    `json:"renewal_price"`
	Increment     uint32    `json:"renewal_credits"`
	Recipient     abi.Bytes `json:"renewal_recipient"`
	MaxCredit     uint32    `json:"max_credits"`
	MaxRaw        int       `json:"max_raw_bytes"`
}

type request struct {
	abi.Request
	PreviousRaw abi.Bytes `json:"previous_tx"`
	FundingRaw  abi.Bytes `json:"funding_tx"`
	MinFee      uint64    `json:"min_fee_sats"`
	MaxFee      uint64    `json:"max_fee_sats"`
	Context     abi.Bytes `json:"context,omitempty"`
}

type result struct {
	abi.Result
	Context       abi.Bytes `json:"context,omitempty"`
	FundingDigest abi.Bytes `json:"funding_digest,omitempty"`
	Fee           uint64    `json:"fee_sats,omitempty"`
}

func fail(status, detail string) result { return result{Result: abi.Fail(status, detail)} }

func load() policy {
	var p policy
	raw, err := hex.DecodeString(compiledPolicy)
	if err != nil || json.Unmarshal(raw, &p) != nil ||
		p.Amount == 0 || p.Amount >= maxMoney || p.Price == 0 || p.Price > maxMoney-p.Amount ||
		p.Increment == 0 || p.Increment > p.MaxCredit || len(p.Recipient) != 20 ||
		p.MaxRaw <= 0 || p.MaxRaw > abi.MaxPayload/4 ||
		len(templateScript) <= prefixSize || !bytes.Equal(templateScript[:3], []byte{0x4c, 129, 3}) ||
		templateScript[prefixSize-1] != 0xab {
		panic("invalid compiled direct Lease policy")
	}
	return p
}

func (p policy) matches(lock []byte) bool {
	return len(lock) == len(templateScript) && bytes.Equal(lock[:3], templateScript[:3]) &&
		bytes.Equal(lock[creditsEnd:], templateScript[creditsEnd:]) &&
		binary.LittleEndian.Uint32(lock[zoneEnd:creditsEnd]) <= p.MaxCredit
}

// compactSize reads canonical Bitcoin vector lengths.
func compactSize(reader *bytes.Reader) (uint64, bool) {
	tag, err := reader.ReadByte()
	if err != nil {
		return 0, false
	}
	switch tag {
	case 253:
		var value uint16
		err = binary.Read(reader, binary.LittleEndian, &value)
		return uint64(value), err == nil && value >= 253
	case 254:
		var value uint32
		err = binary.Read(reader, binary.LittleEndian, &value)
		return uint64(value), err == nil && value > 0xffff
	case 255:
		var value uint64
		err = binary.Read(reader, binary.LittleEndian, &value)
		return value, err == nil && value > 0xffffffff
	default:
		return uint64(tag), true
	}
}

func skip(reader *bytes.Reader, count uint64) bool {
	if count > uint64(reader.Len()) {
		return false
	}
	_, err := reader.Seek(int64(count), io.SeekCurrent)
	return err == nil
}

// previousOutput derives an output from the exact bounded transaction bytes.
// It checks the complete wire envelope, even when the requested output is first.
func (p policy) previousOutput(raw, outpoint []byte) (abi.Output, bool) {
	var output abi.Output
	if len(raw) == 0 || len(raw) > p.MaxRaw || !bytes.Equal(abi.Hash(abi.Hash(raw)), outpoint[:32]) {
		return output, false
	}
	reader := bytes.NewReader(raw)
	if !skip(reader, 4) {
		return output, false
	}
	inputs, ok := compactSize(reader)
	if !ok || inputs == 0 || inputs > uint64(reader.Len()/41) {
		return output, false
	}
	for i := uint64(0); i < inputs; i++ {
		if !skip(reader, 36) {
			return output, false
		}
		size, valid := compactSize(reader)
		if !valid || !skip(reader, size) || !skip(reader, 4) {
			return output, false
		}
	}
	outputs, ok := compactSize(reader)
	wanted := uint64(binary.LittleEndian.Uint32(outpoint[32:]))
	if !ok || wanted >= outputs || outputs > uint64(reader.Len()/9) {
		return output, false
	}
	for i := uint64(0); i < outputs; i++ {
		var amount uint64
		if binary.Read(reader, binary.LittleEndian, &amount) != nil || amount > maxMoney {
			return output, false
		}
		size, valid := compactSize(reader)
		start := len(raw) - reader.Len()
		if !valid || !skip(reader, size) {
			return output, false
		}
		if i == wanted {
			output = abi.Output{Amount: amount, Lock: raw[start : start+int(size)]}
		}
	}
	return output, reader.Len() == 4
}

// The direct policy uses the full sponsor scriptCode. An executable separator
// would instead require the wallet to select a distinct signing path.
func fullFundingCode(code []byte) bool {
	reader := bytes.NewReader(code)
	for reader.Len() != 0 {
		op, _ := reader.ReadByte()
		var size uint32
		switch op {
		case 0xab:
			return false
		case 0x4c:
			length, err := reader.ReadByte()
			if err != nil {
				return false
			}
			size = uint32(length)
		case 0x4d:
			var length uint16
			if binary.Read(reader, binary.LittleEndian, &length) != nil {
				return false
			}
			size = uint32(length)
		case 0x4e:
			if binary.Read(reader, binary.LittleEndian, &size) != nil {
				return false
			}
		default:
			if op < 0x4c {
				size = uint32(op)
			}
		}
		if !skip(reader, uint64(size)) {
			return false
		}
	}
	return true
}

func operation(path string) (byte, bool) {
	switch path {
	case "update":
		return 0, true
	case "transfer":
		return 1, true
	case "renew":
		return 2, true
	case "release":
		return releaseAction, true
	default:
		return 0, false
	}
}

func (p policy) permits(action byte, old, next []byte) bool {
	if !p.matches(next) || !bytes.Equal(old[3:roundEnd], next[3:roundEnd]) {
		return false
	}
	sameOwner := bytes.Equal(old[roundEnd:ownerEnd], next[roundEnd:ownerEnd])
	sameZone := bytes.Equal(old[ownerEnd:zoneEnd], next[ownerEnd:zoneEnd])
	before := uint64(binary.LittleEndian.Uint32(old[zoneEnd:creditsEnd]))
	after := uint64(binary.LittleEndian.Uint32(next[zoneEnd:creditsEnd]))
	switch action {
	case 0:
		return sameOwner && !sameZone && before == after
	case 1:
		if len(p.TransferSlots) != 0 {
			return !sameOwner && sameZone && after == before+uint64(p.Increment)
		}
		return !sameOwner && sameZone && before == after
	case 2:
		return sameOwner && sameZone && after == before+uint64(p.Increment)
	default:
		return false
	}
}

func unsignedLease(t abi.Tx) bool {
	if t.Version != 2 || t.Locktime != 0 || len(t.Inputs) != 2 {
		return false
	}
	for _, input := range t.Inputs {
		if len(input.Outpoint) != 36 || len(input.Script) != 0 || input.Sequence != finalSeq {
			return false
		}
	}
	return !bytes.Equal(t.Inputs[0].Outpoint, t.Inputs[1].Outpoint)
}

func (p policy) run(r request, op string) result {
	if len(r.Prevout.Outpoint) != 36 || r.Prevout.Amount == nil ||
		!p.matches(r.Prevout.Lock) || *r.Prevout.Amount != p.Amount ||
		binary.LittleEndian.Uint32(r.Prevout.Outpoint[32:]) != 0 {
		return fail("NoMatch", "expected the approved direct Lease at output zero")
	}
	if op == "recognize" {
		return result{Result: abi.Result{Status: "Match", Parameters: r.Prevout.Lock[2 : prefixSize-1]}}
	}
	action, known := operation(r.Path)
	if !known {
		return fail("UnsupportedPath", "expected update, transfer, renew or release")
	}
	t := r.Transaction
	if r.Index != 0 || !unsignedLease(t) || !bytes.Equal(t.Inputs[0].Outpoint, r.Prevout.Outpoint) {
		return fail("InvalidCandidate", "expected actual Lease and funding inputs in one unsigned transaction")
	}
	previous, ok := p.previousOutput(r.PreviousRaw, r.Prevout.Outpoint)
	if !ok || previous.Amount != p.Amount || !bytes.Equal(previous.Lock, r.Prevout.Lock) {
		return fail("InvalidPrevious", "actual Lease input differs from the requested output")
	}
	if len(r.Pubkey) != 33 || (r.Pubkey[0] != 2 && r.Pubkey[0] != 3) ||
		!bytes.Equal(abi.Hash160(r.Pubkey), previous.Lock[roundEnd:ownerEnd]) {
		return fail("InvalidAuthorization", "current Lease owner public key is required")
	}
	fundingOutpoint := t.Inputs[1].Outpoint
	funding, ok := p.previousOutput(r.FundingRaw, fundingOutpoint)
	if !ok || funding.Amount > maxMoney-p.Amount || !fullFundingCode(funding.Lock) {
		return fail("InvalidFunding", "actual funding amount, outpoint or scriptCode is invalid")
	}
	fee := funding.Amount
	outputCount := 1
	if action == 1 && len(p.TransferSlots) != 0 {
		outputCount = 6
		if len(p.TransferSlots) != 100 || len(t.Outputs) != outputCount || fee < p.Price || p.Price%5 != 0 {
			return fail("InvalidSuccessor", "expected five occupancy slots")
		}
		for i, out := range t.Outputs[1:] {
			recipient := p
			recipient.Recipient = p.TransferSlots[i*20 : i*20+20]
			if out.Amount != p.Price/5 || !bytes.Equal(out.Lock, recipient.renewalLock()) {
				return fail("InvalidSuccessor", "incorrect transfer occupancy")
			}
		}
		fee -= p.Price
	}
	if action == 2 {
		outputCount = 2
		if len(t.Outputs) != outputCount || fee < p.Price ||
			t.Outputs[1].Amount != p.Price || !bytes.Equal(t.Outputs[1].Lock, p.renewalLock()) {
			return fail("InvalidSuccessor", "renewal must pay the exact approved amount and recipient")
		}
		fee -= p.Price
	}
	if len(t.Outputs) != outputCount || t.Outputs[0].Amount != p.Amount ||
		(action != releaseAction && !p.permits(action, previous.Lock, t.Outputs[0].Lock)) {
		return fail("InvalidSuccessor", "successor differs from the permitted direct Lease transition")
	}
	if r.MinFee == 0 || fee < r.MinFee || fee > r.MaxFee {
		return fail("InvalidFunding", "actual no-change fee is outside the approved range")
	}
	prepared, err := abi.AllPreimage(r.Request, templateScript[prefixSize:])
	if err != nil {
		return fail("CandidateMismatch", err.Error())
	}
	if action == releaseAction {
		// ForkID ALL ends with hashOutputs, locktime and sighash type.
		// The released output must match the Free committed by the Lease lock.
		end := len(prepared.Preimage) - 8
		if !bytes.Equal(prepared.Preimage[end-32:end], previous.Lock[freeHashOffset:prefixSize-1]) {
			return fail("InvalidSuccessor", "release must return the committed Free output")
		}
	}
	sponsor := r.Request
	sponsor.Index = 1
	sponsor.Prevout = abi.Prevout{Outpoint: fundingOutpoint, Amount: &funding.Amount, Lock: funding.Lock}
	fund, err := abi.AllPreimage(sponsor, funding.Lock)
	if err != nil {
		return fail("CandidateMismatch", err.Error())
	}
	bounds := binary.LittleEndian.AppendUint64(nil, r.MinFee)
	bounds = binary.LittleEndian.AppendUint64(bounds, r.MaxFee)
	context := abi.Hash(bytes.Join([][]byte{[]byte("YNS/direct-lease-wasm/1\x00"), prepared.Candidate, r.Pubkey, bounds}, nil))
	if op != "build_script_sig" {
		return result{Result: abi.Result{Status: "Prepared", Prepared: prepared},
			Context: context, FundingDigest: fund.Digest, Fee: fee}
	}
	expected, _ := json.Marshal(prepared)
	supplied, _ := json.Marshal(r.Prepared)
	if !bytes.Equal(expected, supplied) || !bytes.Equal(context, r.Context) {
		return fail("CandidateMismatch", "prepared signature and fee context differs from the bound candidate")
	}
	if len(r.Authorizations) != 1 || !ownerSignature(r.Authorizations[0]) {
		return fail("InvalidAuthorization", "expected one external owner signature with ForkID ALL")
	}
	fields := t.Outputs[0].Lock
	if action == releaseAction {
		fields = previous.Lock
	}
	intent := append([]byte{action}, fields[roundEnd:creditsEnd]...)
	intent = append(intent, r.Pubkey...)
	intent = append(intent, r.Authorizations[0]...)
	witness := abi.Push(fundingOutpoint)
	witness = append(witness, abi.Push(intent)...)
	witness = append(witness, abi.Push(prepared.Preimage)...)
	return result{Result: abi.Result{Status: "Built", ScriptSig: &witness}}
}

func (p policy) renewalLock() []byte {
	lock := append([]byte{0x76, 0xa9, 0x14}, p.Recipient...)
	return append(lock, 0x88, 0xac)
}

func ownerSignature(signature []byte) bool {
	// The owner wallet signs externally and the input Script verifies ECDSA.
	n := len(signature)
	return n >= 9 && n <= 73 && signature[0] == 0x30 && int(signature[1]) == n-3 && signature[n-1] == 0x41
}

func call(op string, length uint32) uint64 {
	r := request{Request: abi.Request{Index: -1}}
	if !abi.DecodeRequest(length, &r) {
		return abi.EncodeResult(fail("InvalidRequest", "invalid JSON request"))
	}
	return abi.EncodeResult(load().run(r, op))
}

//go:wasmexport recognize
func recognize(length uint32) uint64 { return call("recognize", length) }

//go:wasmexport prepare_spend
func prepare(length uint32) uint64 { return call("prepare_spend", length) }

//go:wasmexport build_script_sig
func buildScriptSig(length uint32) uint64 { return call("build_script_sig", length) }

//go:wasmexport build_script_pubkey
func buildScriptPubkey(length uint32) uint64 {
	var request struct {
		Template string               `json:"template"`
		Params   map[string]abi.Bytes `json:"params"`
	}
	if !abi.DecodeRequest(length, &request) {
		return abi.EncodeResult(abi.Fail("InvalidRequest", "invalid lock request"))
	}
	credits := request.Params["credits"]
	if len(credits) == 4 && binary.LittleEndian.Uint32(credits) > load().MaxCredit {
		return abi.EncodeResult(abi.Fail("InvalidParameters", "term credits exceed the approved bound"))
	}
	template := abi.TemplateConfig{Script: templateScript}
	if json.Unmarshal(templateJSON, &template) != nil {
		return abi.EncodeResult(abi.Fail("InvalidTemplate", "invalid template metadata"))
	}
	return abi.BuildScriptPubkey(template, length)
}

func main() {}
