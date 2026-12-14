//go:build wasip1

// Experimental Path ABI. The caller must authenticate policy, lineage and chain view.
package main

import (
	"bytes"
	"crypto/sha256"
	_ "embed"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"

	abi "github.com/linzhm/4thGraph/sdk/go/contractabi"
)

var compiledPolicy string

//go:embed template.script
var templateScript abi.Bytes

//go:embed lock-template.json
var templateJSON []byte

const maxRaw = 2000000
const maxMoney = uint64(2100000000000000)
const alphabet = "abcdefghijklmnopqrstuvwxyz0123456789-"

type policy struct {
	Five       bool      `json:"five"`
	Amount     uint64    `json:"path_amount"`
	FreeAmount uint64    `json:"free_amount"`
	FreeScript abi.Bytes `json:"free_script"`
	Code       []byte    `json:"-"`
}
type request struct {
	abi.Request
	ParentRaw  abi.Bytes `json:"parent_tx"`
	FundingRaw abi.Bytes `json:"funding_tx"`
	Branch     string    `json:"branch"`
	MinFee     uint64    `json:"min_fee_sats"`
	MaxFee     uint64    `json:"max_fee_sats"`
	Context    abi.Bytes `json:"context,omitempty"`
}
type result struct {
	Status        string        `json:"status"`
	Detail        string        `json:"detail,omitempty"`
	Parameters    abi.Bytes     `json:"parameters,omitempty"`
	Prepared      *abi.Prepared `json:"prepared,omitempty"`
	Context       abi.Bytes     `json:"context,omitempty"`
	ScriptSig     *abi.Bytes    `json:"script_sig,omitempty"`
	FundingDigest abi.Bytes     `json:"funding_digest,omitempty"`
	Fee           uint64        `json:"fee_sats,omitempty"`
}

func fail(s, d string) result { return result{Status: s, Detail: d} }
func load() policy {
	var p policy
	raw, e := hex.DecodeString(compiledPolicy)
	if e != nil || json.Unmarshal(raw, &p) != nil || p.Amount == 0 || p.Amount > maxMoney || p.FreeAmount == 0 || p.FreeAmount > maxMoney || len(p.FreeScript) == 0 || len(templateScript) <= 39 || templateScript[0] != 37 || templateScript[38] != 0xab {
		panic("invalid Path policy")
	}
	p.Code = templateScript[39:]
	return p
}
func put64(n uint64) []byte   { return binary.LittleEndian.AppendUint64(nil, n) }
func hash256(b []byte) []byte { h := sha256.Sum256(b); k := sha256.Sum256(h[:]); return k[:] }

// readTx parses the complete bounded Bitcoin wire transaction, rejecting
// truncation, non-canonical compact sizes and trailing bytes.
func readTx(raw []byte) ([]abi.Output, bool) {
	if len(raw) == 0 || len(raw) > maxRaw {
		return nil, false
	}
	pos := 0
	take := func(n int) []byte {
		if n < 0 || n > len(raw)-pos {
			pos = len(raw) + 1
			return nil
		}
		v := raw[pos : pos+n]
		pos += n
		return v
	}
	var readSize func() (uint64, bool)
	readSize = func() (uint64, bool) {
		x := take(1)
		if len(x) != 1 {
			return 0, false
		}
		n := uint64(x[0])
		if n < 253 {
			return n, true
		}
		size := 2
		if n == 254 {
			size = 4
		}
		if n == 255 {
			size = 8
		}
		b := take(size)
		if len(b) != size {
			return 0, false
		}
		switch size {
		case 2:
			n = uint64(binary.LittleEndian.Uint16(b))
			if n < 253 {
				return 0, false
			}
		case 4:
			n = uint64(binary.LittleEndian.Uint32(b))
			if n <= 65535 {
				return 0, false
			}
		case 8:
			n = binary.LittleEndian.Uint64(b)
			if n <= 0xffffffff {
				return 0, false
			}
		}
		return n, true
	}
	if len(take(4)) != 4 {
		return nil, false
	}
	ni, ok := readSize()
	if !ok || ni == 0 || ni > uint64(len(raw)/41) {
		return nil, false
	}
	for i := uint64(0); i < ni; i++ {
		if len(take(36)) != 36 {
			return nil, false
		}
		n, ok := readSize()
		if !ok || n > uint64(len(raw)) || len(take(int(n))) != int(n) || len(take(4)) != 4 {
			return nil, false
		}
	}
	no, ok := readSize()
	if !ok || no == 0 || no > uint64(len(raw)/9) {
		return nil, false
	}
	outs := make([]abi.Output, 0, int(no))
	for i := uint64(0); i < no; i++ {
		v := take(8)
		if len(v) != 8 {
			return nil, false
		}
		amount := binary.LittleEndian.Uint64(v)
		n, ok := readSize()
		if !ok || n > uint64(len(raw)) {
			return nil, false
		}
		lock := take(int(n))
		if len(lock) != int(n) || amount > maxMoney {
			return nil, false
		}
		outs = append(outs, abi.Output{Amount: amount, Lock: lock})
	}
	return outs, len(take(4)) == 4 && pos == len(raw)
}
func noSeparator(code []byte) bool {
	for i := 0; i < len(code); {
		op := code[i]
		i++
		n := uint64(0)
		switch {
		case op == 0xab:
			return false
		case op <= 75:
			n = uint64(op)
		case op == 76:
			if i >= len(code) {
				return false
			}
			n = uint64(code[i])
			i++
		case op == 77:
			if len(code)-i < 2 {
				return false
			}
			n = uint64(binary.LittleEndian.Uint16(code[i:]))
			i += 2
		case op == 78:
			if len(code)-i < 4 {
				return false
			}
			n = uint64(binary.LittleEndian.Uint32(code[i:]))
			i += 4
		}
		if n > uint64(len(code)-i) {
			return false
		}
		i += int(n)
	}
	return true
}

func (p policy) state(o abi.Output) ([]byte, []byte, bool) {
	suffix := append([]byte{0xab}, p.Code...)
	if o.Amount != p.Amount || !bytes.HasSuffix(o.Lock, suffix) {
		return nil, nil, false
	}
	encoded := o.Lock[:len(o.Lock)-len(suffix)]
	if len(encoded) < 38 {
		return nil, nil, false
	}
	var raw []byte
	if encoded[0] < 76 && int(encoded[0]) == len(encoded)-1 {
		raw = encoded[1:]
	} else if len(encoded) >= 2 && encoded[0] == 76 && int(encoded[1]) == len(encoded)-2 && encoded[1] >= 76 {
		raw = encoded[2:]
	} else {
		return nil, nil, false
	}
	if len(raw) < 37 || len(raw) > 100 {
		return nil, nil, false
	}
	mask, prefix := raw[:37], raw[37:]
	for _, b := range mask {
		if b > 1 {
			return nil, nil, false
		}
	}
	for i, b := range prefix {
		if !bytes.ContainsRune([]byte(alphabet), rune(b)) || (i == 0 && b == '-') {
			return nil, nil, false
		}
	}
	return mask, prefix, true
}
func (p policy) path(mask, prefix []byte) abi.Output {
	state := append(append([]byte(nil), mask...), prefix...)
	lock := append(abi.Push(state), 0xab)
	lock = append(lock, p.Code...)
	return abi.Output{Amount: p.Amount, Lock: lock}
}
func eq(a, b abi.Output) bool { return a.Amount == b.Amount && bytes.Equal(a.Lock, b.Lock) }
func context(r request) []byte {
	h := sha256.New()
	h.Write([]byte("YNS/character-path/context/v1\x00"))
	for _, b := range [][]byte{r.ParentRaw, r.FundingRaw, []byte(r.Branch), put64(r.MinFee), put64(r.MaxFee)} {
		h.Write(put64(uint64(len(b))))
		h.Write(b)
	}
	return h.Sum(nil)
}
func (p policy) run(r request, op string) result {
	if len(r.Prevout.Outpoint) != 36 || r.Prevout.Amount == nil || r.Prevout.Lock == nil {
		return fail("MissingContext", "actual prevout required")
	}
	mask, prefix, ok := p.state(abi.Output{Amount: *r.Prevout.Amount, Lock: r.Prevout.Lock})
	if !ok {
		return fail("NoMatch", "not an approved Path state")
	}
	if op == "recognize" {
		return result{Status: "Match", Parameters: append(append([]byte(nil), mask...), prefix...)}
	}
	if r.Path != "expand" || r.Index != 0 || len(r.Branch) != 1 {
		return fail("UnsupportedPath", "expected one ASCII branch and Path input zero")
	}
	ordinal := bytes.IndexByte([]byte(alphabet), r.Branch[0])
	ch := r.Branch[0]
	if ordinal < 0 || mask[ordinal] != 0 || len(prefix) >= 63 || (ch == '-' && (len(prefix) == 0 || len(prefix) == 62)) {
		return fail("InvalidBranch", "branch is unavailable or noncanonical")
	}
	parent, ok := readTx(r.ParentRaw)
	if !ok {
		return fail("InvalidPrevious", "invalid bounded parent transaction")
	}
	funding, ok := readTx(r.FundingRaw)
	if !ok {
		return fail("InvalidFunding", "invalid bounded funding transaction")
	}
	t := r.Transaction
	if t.Version != 2 || t.Locktime != 0 || len(t.Inputs) != 2 {
		return fail("InvalidCandidate", "expected two unsigned inputs")
	}
	for _, in := range t.Inputs {
		if len(in.Outpoint) != 36 || len(in.Script) != 0 || in.Sequence != 0xffffffff {
			return fail("InvalidCandidate", "unsigned final inputs required")
		}
	}
	pid, fid := hash256(r.ParentRaw), hash256(r.FundingRaw)
	av, bv := binary.LittleEndian.Uint32(t.Inputs[0].Outpoint[32:]), binary.LittleEndian.Uint32(t.Inputs[1].Outpoint[32:])
	if !bytes.Equal(t.Inputs[0].Outpoint[:32], pid) || uint64(av) >= uint64(len(parent)) || !bytes.Equal(t.Inputs[0].Outpoint, r.Prevout.Outpoint) || !eq(parent[av], abi.Output{Amount: *r.Prevout.Amount, Lock: r.Prevout.Lock}) {
		return fail("InvalidPrevious", "actual Path parent mismatch")
	}
	if !bytes.Equal(t.Inputs[1].Outpoint[:32], fid) || uint64(bv) >= uint64(len(funding)) || bytes.Equal(t.Inputs[0].Outpoint, t.Inputs[1].Outpoint) || !noSeparator(funding[bv].Lock) {
		return fail("InvalidFunding", "actual funding prevout mismatch or unsupported script")
	}
	nextMask := append([]byte(nil), mask...)
	nextMask[ordinal] = 1
	child := append(append([]byte(nil), prefix...), ch)
	expected := []abi.Output{}
	if ch != '-' && (!p.Five || len(child) >= 5) {
		expected = append(expected, abi.Output{Amount: p.FreeAmount, Lock: p.FreeScript})
	}
	expected = append(expected, p.path(nextMask, prefix), p.path(make([]byte, 37), child))
	if len(t.Outputs) != len(expected) {
		return fail("InvalidCandidate", "incorrect output count")
	}
	var totalOut uint64
	for i, o := range expected {
		if !eq(o, t.Outputs[i]) || totalOut > maxMoney-o.Amount {
			return fail("InvalidCandidate", "ordered outputs differ")
		}
		totalOut += o.Amount
	}
	if funding[bv].Amount > maxMoney-p.Amount {
		return fail("InvalidFunding", "input sum exceeds maximum")
	}
	total := funding[bv].Amount + p.Amount
	if total < totalOut || r.MinFee == 0 || r.MinFee > r.MaxFee || total-totalOut < r.MinFee || total-totalOut > r.MaxFee {
		return fail("InvalidFunding", "fee outside approved bounds")
	}
	prepared, err := abi.AllPreimage(r.Request, p.Code)
	if err != nil {
		return fail("InvalidCandidate", err.Error())
	}
	fr := r.Request
	fr.Index = 1
	fr.Prevout = abi.Prevout{Outpoint: t.Inputs[1].Outpoint, Amount: &funding[bv].Amount, Lock: funding[bv].Lock}
	fp, err := abi.AllPreimage(fr, funding[bv].Lock)
	if err != nil {
		return fail("InvalidFunding", err.Error())
	}
	if op == "prepare_spend" {
		return result{Status: "Prepared", Prepared: prepared, Context: context(r), FundingDigest: fp.Digest, Fee: total - totalOut}
	}
	if op != "build_script_sig" {
		return fail("InvalidRequest", "unknown operation")
	}
	a, _ := json.Marshal(prepared)
	b, _ := json.Marshal(r.Prepared)
	if r.Prepared == nil || !bytes.Equal(a, b) || !bytes.Equal(r.Context, context(r)) {
		return fail("CandidateMismatch", "candidate or context changed")
	}
	if len(r.Authorizations) != 0 {
		return fail("InvalidAuthorization", "Path does not accept authorizations")
	}
	witness := abi.Push(t.Inputs[1].Outpoint)
	if ordinal == 0 {
		witness = append(witness, 0)
	} else if ordinal <= 16 {
		witness = append(witness, byte(0x50+ordinal))
	} else {
		witness = append(witness, abi.Push([]byte{byte(ordinal)})...)
	}
	free := []byte{}
	if ch != '-' && (!p.Five || len(child) >= 5) {
		n := len(p.FreeScript)
		free = put64(p.FreeAmount)
		if n < 253 {
			free = append(free, byte(n))
		} else if n <= 65535 {
			free = binary.LittleEndian.AppendUint16(append(free, 253), uint16(n))
		} else {
			free = binary.LittleEndian.AppendUint32(append(free, 254), uint32(n))
		}
		free = append(free, p.FreeScript...)
	}
	witness = append(witness, abi.Push(free)...)
	witness = append(witness, abi.Push(prepared.Preimage)...)
	return result{Status: "Built", ScriptSig: &witness}
}
func dispatch(op string, n uint32) uint64 {
	r := request{Request: abi.Request{Index: -1}}
	if !abi.DecodeRequest(n, &r) {
		return abi.EncodeResult(fail("InvalidRequest", "invalid request"))
	}
	return abi.EncodeResult(load().run(r, op))
}

//go:wasmexport recognize
func recognize(n uint32) uint64 { return dispatch("recognize", n) }

//go:wasmexport prepare_spend
func prepare(n uint32) uint64 { return dispatch("prepare_spend", n) }

//go:wasmexport build_script_sig
func build(n uint32) uint64 { return dispatch("build_script_sig", n) }

//go:wasmexport build_script_pubkey
func buildScriptPubkey(n uint32) uint64 {
	t := abi.TemplateConfig{Script: templateScript}
	if json.Unmarshal(templateJSON, &t) != nil {
		return abi.EncodeResult(abi.Fail("InvalidTemplate", "invalid template metadata"))
	}
	return abi.BuildScriptPubkey(t, n)
}

func main() {}
