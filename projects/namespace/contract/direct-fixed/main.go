//go:build wasip1

// Experimental fixed-height direct-pay OPEN, BID and SETTLE. It binds transaction bytes but
// does not establish namespace provenance, chain inclusion or unspentness.
package main

import (
	"bytes"
	"crypto/sha256"
	_ "embed"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"math/big"

	abi "github.com/linzhm/4thGraph/sdk/go/contractabi"
)

var compiledPolicy string

//go:embed template.script
var templateScript abi.Bytes

//go:embed lock-template.json
var templateJSON []byte

const (
	prefix              = 140
	reserve             = uint64(22000)
	maxMoney            = uint64(2100000000000000)
	maxQuote            = maxMoney - reserve
	maxRaw              = 2000000
	rowSize             = 28
	finalSequence       = uint32(0xffffffff)
	leaseDeliveryOffset = 3 // OP_PUSHDATA1, length, and Lease tag
)

type openRule struct {
	Mode             uint32    `json:"mode"`
	Signatures       int       `json:"signatures"`
	ScriptCodeOffset int       `json:"script_code_offset"`
	ScriptPubkeyHash abi.Bytes `json:"script_pubkey_sha256"`
}

type policy struct {
	PriceFloor         uint64      `json:"price_floor"`
	MaxRows            int         `json:"max_rows"`
	Payees             []abi.Bytes `json:"prefix_payees"`
	Open               openRule    `json:"open"`
	FreeFive           bool        `json:"free_five"`
	VariableOpen       bool        `json:"variable_open"`
	OpenDomain         abi.Bytes   `json:"open_domain"`
	FreeState          abi.Bytes   `json:"free_state"`
	LeaseTemplate      abi.Bytes   `json:"lease_template"`
	SettlementSequence uint32      `json:"settlement_sequence"`
	Code               []byte      `json:"-"`
	FreeLock           []byte      `json:"-"`
}
type request struct {
	abi.Request
	PreviousRaw abi.Bytes `json:"previous_tx"`
	FundingRaw  abi.Bytes `json:"funding_tx"`
	WeightTable abi.Bytes `json:"weight_table"`
	MinFee      uint64    `json:"min_fee_sats"`
	MaxFee      uint64    `json:"max_fee_sats"`
	Context     abi.Bytes `json:"context,omitempty"`
}
type result struct {
	Status         string        `json:"status"`
	Detail         string        `json:"detail,omitempty"`
	Parameters     abi.Bytes     `json:"parameters,omitempty"`
	Prepared       *abi.Prepared `json:"prepared,omitempty"`
	Context        abi.Bytes     `json:"context,omitempty"`
	ScriptSig      *abi.Bytes    `json:"script_sig,omitempty"`
	FundingDigest  abi.Bytes     `json:"funding_digest,omitempty"`
	Fee            uint64        `json:"fee_sats,omitempty"`
	SuccessorTable abi.Bytes     `json:"successor_table,omitempty"`
	OpeningTable   abi.Bytes     `json:"opening_table,omitempty"`
}
type row struct {
	key    []byte
	weight uint64
}

func fail(s, d string) result { return result{Status: s, Detail: d} }
func load() policy {
	var p policy
	raw, e := hex.DecodeString(compiledPolicy)
	if e != nil || json.Unmarshal(raw, &p) != nil || len(templateScript) <= prefix || p.MaxRows <= 0 || p.MaxRows > 545 ||
		len(p.Payees) != 6 || p.PriceFloor == 0 || p.PriceFloor > maxQuote {
		panic("invalid compiled direct policy")
	}
	for _, v := range p.Payees {
		if len(v) != 20 {
			panic("invalid payee")
		}
	}
	if len(p.LeaseTemplate) <= 132 || !bytes.Equal(p.LeaseTemplate[:3], []byte{0x4c, 129, 3}) ||
		p.LeaseTemplate[131] != 0xab || p.SettlementSequence != 0xfffffffe {
		panic("invalid compiled settlement template")
	}
	p.Code = templateScript[prefix:]
	freePrefix := append(abi.Push(p.FreeState), 0xab)
	p.FreeLock = append(freePrefix, p.Code...)
	freeHash := sha256.Sum256(p.FreeLock)
	if len(p.FreeState) != 97 || p.FreeState[0] != 2 || len(p.OpenDomain) != sha256.Size ||
		p.Open.Mode != 65 || p.Open.Signatures != 0 || p.Open.ScriptCodeOffset != len(freePrefix) ||
		!bytes.Equal(p.Open.ScriptPubkeyHash, freeHash[:]) {
		panic("invalid compiled Free template")
	}
	return p
}
func put64(n uint64) []byte   { return binary.LittleEndian.AppendUint64(nil, n) }
func hash256(b []byte) []byte { h := sha256.Sum256(b); k := sha256.Sum256(h[:]); return k[:] }
func littlecmp(a, b []byte) int {
	for i := len(a) - 1; i >= 0; i-- {
		if a[i] < b[i] {
			return -1
		}
		if a[i] > b[i] {
			return 1
		}
	}
	return 0
}
func decodeTable(raw []byte, limit int) ([]row, uint64, bool) {
	if raw == nil || len(raw) == 0 || len(raw)%rowSize != 0 || len(raw) > limit*rowSize {
		return nil, 0, false
	}
	rows := make([]row, 0, len(raw)/rowSize)
	var total uint64
	for i := 0; i < len(raw); i += rowSize {
		key := raw[i : i+20]
		weight := binary.LittleEndian.Uint64(raw[i+20 : i+28])
		if weight == 0 || weight > maxQuote || (len(rows) > 0 && littlecmp(rows[len(rows)-1].key, key) >= 0) || total > 17*maxQuote-weight {
			return nil, 0, false
		}
		rows = append(rows, row{key, weight})
		total += weight
	}
	return rows, total, true
}
func (p policy) state(lock []byte) ([]byte, bool) {
	if len(lock) != prefix+len(p.Code) || lock[0] != 0x4c || lock[1] != 137 || lock[139] != 0xab || lock[2] > 1 || !bytes.Equal(lock[prefix:], p.Code) {
		return nil, false
	}
	s := lock[2:139]
	q := binary.LittleEndian.Uint64(s[85:93])
	gate := binary.LittleEndian.Uint32(s[93:97])
	return s, q >= p.PriceFloor && q <= maxQuote && gate > 1 && gate < 500000000
}

func (p policy) successorPair(outputs []abi.Output) ([]byte, bool) {
	if len(outputs) < 2 || outputs[0].Amount != reserve-1 || outputs[1].Amount != 1 {
		return nil, false
	}
	a, ok0 := p.state(outputs[0].Lock)
	b, ok1 := p.state(outputs[1].Lock)
	if !ok0 || !ok1 || a[0] != 0 || b[0] != 1 || !bytes.Equal(a[1:], b[1:]) {
		return nil, false
	}
	return a, true
}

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
func p2pkh(key []byte) []byte {
	b := append([]byte{0x76, 0xa9, 0x14}, key...)
	return append(b, 0x88, 0xac)
}
func matches(out abi.Output, amount uint64, lock []byte) bool {
	return out.Amount == amount && bytes.Equal(out.Lock, lock)
}

func matchesPayments(actual, expected []abi.Output) bool {
	if len(actual) != len(expected) {
		return false
	}
	for i, out := range expected {
		if !matches(actual[i], out.Amount, out.Lock) {
			return false
		}
	}
	return true
}

func prefixShare(quote uint64, index int) uint64 {
	share := quote / 64
	if quote%64 > uint64(index) {
		share++
	}
	return share
}

func unsigned(t abi.Tx, inputCount int) bool {
	if t.Version != 2 || len(t.Inputs) != inputCount {
		return false
	}
	for _, in := range t.Inputs {
		if len(in.Outpoint) != 36 || len(in.Script) != 0 {
			return false
		}
	}
	return true
}

func fundingOutput(r request) (abi.Output, bool) {
	outputs, ok := readTx(r.FundingRaw)
	if !ok {
		return abi.Output{}, false
	}
	inputs := r.Transaction.Inputs
	outpoint := inputs[len(inputs)-1].Outpoint
	vout := binary.LittleEndian.Uint32(outpoint[32:])
	if !bytes.Equal(outpoint[:32], hash256(r.FundingRaw)) || uint64(vout) >= uint64(len(outputs)) ||
		!noSeparator(outputs[vout].Lock) {
		return abi.Output{}, false
	}
	for _, in := range inputs[:len(inputs)-1] {
		if bytes.Equal(outpoint, in.Outpoint) {
			return abi.Output{}, false
		}
	}
	return outputs[vout], true
}

func serialOutput(out abi.Output) []byte {
	b := put64(out.Amount)
	n := len(out.Lock)
	switch {
	case n < 253:
		b = append(b, byte(n))
	case n <= 65535:
		b = binary.LittleEndian.AppendUint16(append(b, 253), uint16(n))
	default:
		b = binary.LittleEndian.AppendUint32(append(b, 254), uint32(n))
	}
	return append(b, out.Lock...)
}
func share(reward, cumulative, total uint64) uint64 {
	a := new(big.Int).Mul(new(big.Int).SetUint64(reward), new(big.Int).SetUint64(cumulative))
	return a.Div(a, new(big.Int).SetUint64(total)).Uint64()
}
func context(r request) []byte {
	h := sha256.New()
	h.Write([]byte("YNS/direct-" + r.Path + "-wasm/context/v1\x00"))
	for _, v := range [][]byte{r.PreviousRaw, r.FundingRaw, r.WeightTable, put64(r.MinFee), put64(r.MaxFee)} {
		h.Write(put64(uint64(len(v))))
		h.Write(v)
	}
	return h.Sum(nil)
}

func (p policy) run(r request, op string) result {
	if len(r.Prevout.Outpoint) != 36 || r.Prevout.Amount == nil || r.Prevout.Lock == nil {
		return fail("MissingContext", "actual prevout required")
	}
	if r.Path == "open" {
		return p.open(r, op)
	}
	state, ok := p.state(r.Prevout.Lock)
	if !ok || binary.LittleEndian.Uint32(r.Prevout.Outpoint[32:]) != uint32(state[0]) || *r.Prevout.Amount != reserve-1-uint64(state[0])*(reserve-2) {
		return fail("NoMatch", "not an approved pair output")
	}
	if op == "recognize" {
		return result{Status: "Match", Parameters: state}
	}
	if (r.Path != "bid" && r.Path != "settle") || r.Index != int(state[0]) {
		return fail("UnsupportedPath", "expected pair BID or SETTLE input")
	}
	if r.Path == "bid" && r.WeightTable == nil {
		return fail("MissingContext", "weight table is required")
	}
	prev, ok := readTx(r.PreviousRaw)
	if !ok || len(prev) < 2 {
		return fail("InvalidPrevious", "invalid bounded predecessor transaction")
	}
	t := r.Transaction
	if !unsigned(t, 3) || (r.Path == "bid" && (t.Locktime != 0 || len(t.Outputs) < 3)) {
		return fail("InvalidCandidate", "expected an unsigned direct-pay transaction")
	}
	prevID := hash256(r.PreviousRaw)
	for i := 0; i < 2; i++ {
		expected := binary.LittleEndian.AppendUint32(append([]byte(nil), prevID...), uint32(i))
		s, valid := p.state(prev[i].Lock)
		if !bytes.Equal(t.Inputs[i].Outpoint, expected) || !valid || s[0] != byte(i) || !bytes.Equal(s[1:], state[1:]) || prev[i].Amount != reserve-1-uint64(i)*(reserve-2) {
			return fail("InvalidPrevious", "actual paired predecessor differs")
		}
	}
	if !bytes.Equal(r.Prevout.Outpoint, t.Inputs[r.Index].Outpoint) || !matches(prev[r.Index], *r.Prevout.Amount, r.Prevout.Lock) {
		return fail("InvalidPrevious", "requested prevout differs from predecessor bytes")
	}
	sponsor, valid := fundingOutput(r)
	if !valid {
		return fail("InvalidFunding", "funding outpoint or script is invalid")
	}
	if r.Path == "settle" {
		return p.settle(r, op, state, sponsor)
	}
	return p.bid(r, op, state, sponsor)
}

func (p policy) open(r request, op string) result {
	if binary.LittleEndian.Uint32(r.Prevout.Outpoint[32:]) != 0 || *r.Prevout.Amount != reserve ||
		!bytes.Equal(r.Prevout.Lock, p.FreeLock) {
		return fail("NoMatch", "not the approved Free output")
	}
	if op == "recognize" {
		return result{Status: "Match", Parameters: p.FreeState}
	}
	if r.Index != 0 {
		return fail("UnsupportedPath", "expected Free input at index zero")
	}
	if r.WeightTable != nil {
		return fail("InvalidTable", "opening derives its weight table")
	}
	t := r.Transaction
	if !unsigned(t, 2) || t.Locktime != 0 || t.Inputs[0].Sequence != finalSequence ||
		t.Inputs[1].Sequence != finalSequence {
		return fail("InvalidCandidate", "expected an unsigned opening transaction with final inputs")
	}
	previous, valid := readTx(r.PreviousRaw)
	if !valid || !bytes.Equal(t.Inputs[0].Outpoint, r.Prevout.Outpoint) ||
		!bytes.Equal(r.Prevout.Outpoint[:32], hash256(r.PreviousRaw)) || !matches(previous[0], reserve, p.FreeLock) {
		return fail("InvalidPrevious", "actual Free outpoint differs")
	}
	sponsor, valid := fundingOutput(r)
	if !valid {
		return fail("InvalidFunding", "funding outpoint or script is invalid")
	}
	if p.FreeFive && len(t.Outputs) == 1 {
		lock := bytes.Clone(p.LeaseTemplate)
		if len(t.Outputs[0].Lock) != len(lock) {
			return fail("InvalidSuccessor", "wrong Lease size")
		}
		round := sha256.Sum256(append(bytes.Clone(p.OpenDomain), r.Prevout.Outpoint...))
		copy(lock[leaseDeliveryOffset:], round[:])
		payload := t.Outputs[0].Lock[leaseDeliveryOffset+32 : leaseDeliveryOffset+84]
		copy(lock[leaseDeliveryOffset+32:], payload)
		if !matches(t.Outputs[0], reserve, lock) {
			return fail("InvalidSuccessor", "wrong initial Lease")
		}
		return p.finish(r, op, sponsor, 0, payload, nil)
	}
	state, valid := p.successorPair(t.Outputs)
	if !valid {
		return fail("InvalidSuccessor", "opening pair or floor differs")
	}
	amount := binary.LittleEndian.Uint64(state[85:93])
	if amount < p.PriceFloor || amount > maxQuote || (!p.VariableOpen && amount != p.PriceFloor) {
		return fail("InvalidSuccessor", "opening quote differs from policy")
	}
	round := sha256.Sum256(bytes.Join([][]byte{p.OpenDomain, r.Prevout.Outpoint, state[93:97]}, nil))
	table := append(bytes.Clone(state[33:53]), state[85:93]...)
	weightRoot := sha256.Sum256(table)
	if !bytes.Equal(state[1:33], round[:]) || !bytes.Equal(state[97:129], weightRoot[:]) ||
		binary.LittleEndian.Uint64(state[129:137]) != amount {
		return fail("InvalidSuccessor", "opening round or weight commitment differs")
	}
	payments := make([]abi.Output, 0, len(p.Payees)+1)
	remainder := amount
	for i, key := range p.Payees {
		share := prefixShare(amount, i)
		if share != 0 {
			payments = append(payments, abi.Output{Amount: share, Lock: p2pkh(key)})
			remainder -= share
		}
	}
	if remainder != 0 {
		payments = append(payments, abi.Output{Amount: remainder, Lock: p2pkh(p.Payees[0])})
	}
	if !matchesPayments(t.Outputs[2:], payments) {
		return fail("InvalidSuccessor", "ordered opening payments differ")
	}
	return p.finish(r, op, sponsor, amount, state[33:], table)
}

func (p policy) settle(r request, op string, state []byte, sponsor abi.Output) result {
	if r.WeightTable != nil {
		return fail("InvalidTable", "settlement does not take a weight table")
	}
	t := r.Transaction
	gate := binary.LittleEndian.Uint32(state[93:97])
	if t.Locktime != gate-1 || t.Inputs[0].Sequence != p.SettlementSequence ||
		t.Inputs[1].Sequence != p.SettlementSequence || t.Inputs[2].Sequence != finalSequence {
		return fail("InvalidCandidate", "settlement locktime or input sequence differs")
	}
	// The compiled Lease supplies the term, unused fields, Free hash and Code.
	// The actual pair supplies only the round, leader and Zone.
	lock := bytes.Clone(p.LeaseTemplate)
	copy(lock[leaseDeliveryOffset:], state[1:85])
	if len(t.Outputs) != 1 || !matches(t.Outputs[0], reserve, lock) {
		return fail("InvalidSuccessor", "expected exactly the Lease committed by the actual pair")
	}
	return p.finish(r, op, sponsor, 0, nil, nil)
}

func (p policy) bid(r request, op string, state []byte, sponsor abi.Output) result {
	t := r.Transaction
	rows, total, ok := decodeTable(r.WeightTable, p.MaxRows)
	if !ok {
		return fail("InvalidTable", "missing, unsorted or oversized weights")
	}
	h := sha256.Sum256(r.WeightTable)
	if !bytes.Equal(state[97:129], h[:]) || binary.LittleEndian.Uint64(state[129:137]) != total {
		return fail("InvalidTable", "weights do not match predecessor commitment")
	}
	old := binary.LittleEndian.Uint64(state[85:93])
	leaderFound := false
	for _, v := range rows {
		if bytes.Equal(v.key, state[33:53]) && v.weight == old {
			leaderFound = true
		}
	}
	if !leaderFound {
		return fail("InvalidTable", "leader weight does not match price")
	}
	a, valid := p.successorPair(t.Outputs)
	if !valid || !bytes.Equal(a[1:33], state[1:33]) || !bytes.Equal(a[93:97], state[93:97]) {
		return fail("InvalidSuccessor", "successor pair differs")
	}
	quote := binary.LittleEndian.Uint64(a[85:93])
	if quote < old+(old+15)/16 {
		return fail("InvalidSuccessor", "bid is below minimum increment")
	}
	bidder := a[33:53]
	pos := 0
	for pos < len(rows) && littlecmp(rows[pos].key, bidder) < 0 {
		pos++
	}
	next := make([]byte, 0, len(r.WeightTable)+rowSize)
	for i := 0; i <= len(rows); i++ {
		if i == pos {
			next = append(next, bidder...)
			next = append(next, put64(quote)...)
		}
		if i < len(rows) && !(i == pos && bytes.Equal(rows[i].key, bidder)) {
			next = append(next, rows[i].key...)
			next = append(next, put64(rows[i].weight)...)
		}
	}
	_, nextTotal, valid := decodeTable(next, p.MaxRows)
	nh := sha256.Sum256(next)
	if !valid || !bytes.Equal(a[97:129], nh[:]) || binary.LittleEndian.Uint64(a[129:137]) != nextTotal {
		return fail("InvalidSuccessor", "successor weight commitment differs")
	}
	expected := []abi.Output{{Amount: old, Lock: p2pkh(state[33:53])}}
	spread := quote - old
	var prefixTotal uint64
	for i, key := range p.Payees {
		v := prefixShare(quote, i) - prefixShare(old, i)
		prefixTotal += v
		if v > 0 {
			expected = append(expected, abi.Output{Amount: v, Lock: p2pkh(key)})
		}
	}
	if prefixTotal > spread {
		return fail("InvalidSuccessor", "prefix payout exceeds spread")
	}
	reward := spread - prefixTotal
	var cumulative uint64
	var payoutBytes []byte
	for _, v := range rows {
		amount := share(reward, cumulative+v.weight, total) - share(reward, cumulative, total)
		cumulative += v.weight
		if amount > 0 {
			out := abi.Output{Amount: amount, Lock: p2pkh(v.key)}
			expected = append(expected, out)
			payoutBytes = append(payoutBytes, serialOutput(out)...)
		}
	}
	if !matchesPayments(t.Outputs[2:], expected) {
		return fail("InvalidSuccessor", "ordered payment differs")
	}
	payload := append(append([]byte(nil), a[33:93]...), a[97:137]...)
	if state[0] == 0 {
		payload = binary.LittleEndian.AppendUint16(payload, uint16(pos*rowSize))
		payload = append(payload, r.WeightTable...)
	} else {
		payload = append(payload, payoutBytes...)
	}
	return p.finish(r, op, sponsor, quote, payload, next)
}

func (p policy) finish(r request, op string, sponsor abi.Output, payment uint64, payload, table []byte) result {
	if sponsor.Amount > maxMoney-reserve || sponsor.Amount < payment || r.MinFee == 0 || r.MinFee > r.MaxFee {
		return fail("InvalidFunding", "invalid fee bounds")
	}
	fee := sponsor.Amount - payment
	if fee < r.MinFee || fee > r.MaxFee {
		return fail("InvalidFunding", "fee outside approved range")
	}
	normal, err := abi.AllPreimage(r.Request, p.Code)
	if err != nil {
		return fail("InvalidCandidate", err.Error())
	}
	fundingIndex := len(r.Transaction.Inputs) - 1
	fundingOut := r.Transaction.Inputs[fundingIndex].Outpoint
	fundingRequest := r.Request
	fundingRequest.Index = fundingIndex
	fundingRequest.Prevout = abi.Prevout{Outpoint: fundingOut, Amount: &sponsor.Amount, Lock: sponsor.Lock}
	funding, err := abi.AllPreimage(fundingRequest, sponsor.Lock)
	if err != nil {
		return fail("InvalidFunding", err.Error())
	}
	if op == "prepare_spend" {
		prepared := result{Status: "Prepared", Prepared: normal, Context: context(r), FundingDigest: funding.Digest, Fee: fee}
		if r.Path == "open" {
			prepared.OpeningTable = table
		} else {
			prepared.SuccessorTable = table
		}
		return prepared
	}
	if op != "build_script_sig" {
		return fail("InvalidRequest", "unknown operation")
	}
	supplied := r.Prepared
	x, _ := json.Marshal(normal)
	y, _ := json.Marshal(supplied)
	if supplied == nil || !bytes.Equal(x, y) || !bytes.Equal(r.Context, context(r)) {
		return fail("CandidateMismatch", "approval differs from actual candidate or auxiliary evidence")
	}
	if len(r.Authorizations) != 0 {
		return fail("InvalidAuthorization", "covenant inputs do not take signatures")
	}
	witness := append(abi.Push(fundingOut), abi.Push(payload)...)
	witness = append(witness, abi.Push(normal.Preimage)...)
	return result{Status: "Built", ScriptSig: &witness}
}
func dispatch(op string, n uint32) uint64 {
	r := request{Request: abi.Request{Index: -1}}
	if !abi.DecodeRequest(n, &r) {
		return abi.EncodeResult(fail("InvalidRequest", "invalid project request"))
	}
	return abi.EncodeResult(load().run(r, op))
}

//go:wasmexport recognize
func recognize(n uint32) uint64 { return dispatch("recognize", n) }

//go:wasmexport prepare_spend
func prepare(n uint32) uint64 { return dispatch("prepare_spend", n) }

//go:wasmexport build_script_sig
func buildScriptSig(n uint32) uint64 { return dispatch("build_script_sig", n) }

//go:wasmexport build_script_pubkey
func buildScriptPubkey(n uint32) uint64 {
	t := abi.TemplateConfig{Script: templateScript}
	if json.Unmarshal(templateJSON, &t) != nil {
		return abi.EncodeResult(abi.Fail("InvalidTemplate", "invalid template metadata"))
	}
	return abi.BuildScriptPubkey(t, n)
}
func main() {}
