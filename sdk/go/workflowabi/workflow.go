//go:build wasip1

// Package workflowabi implements a narrowly scoped, stateless two-step example.
// It does not execute or authenticate Bitcoin Script or chain history.
package workflowabi

import (
	"bytes"
	"crypto/sha256"
	"encoding/asn1"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"math/big"
)

const Profile = "4thgraph.demo.p2pkh-two-step/1"
const maxMoney = uint64(2100000000000000)

type Input struct {
	Parent   Tx      `json:"parent"`
	Vout     *uint32 `json:"vout"`
	Pubkey   Bytes   `json:"pubkey"`
	Sequence *uint32 `json:"sequence"`
	Sighash  uint32  `json:"sighash"`
}
type Continuation struct {
	Stage         string   `json:"stage"`
	Predecessor   Bytes    `json:"predecessor_txid_wire,omitempty"`
	OutputIndices []uint32 `json:"output_indices,omitempty"`
}
type OutputSpec struct {
	Amount     *uint64 `json:"amount"`
	PubkeyHash Bytes   `json:"pubkey_hash"`
}
type Authorization struct {
	RequestID string `json:"request_id"`
	Signature Bytes  `json:"signature_der"`
}
type Request struct {
	Profile        string          `json:"profile"`
	Continuation   Continuation    `json:"continuation"`
	Inputs         []Input         `json:"inputs"`
	Outputs        []OutputSpec    `json:"outputs"`
	Locktime       *uint32         `json:"locktime"`
	Prepared       *Prepared       `json:"prepared,omitempty"`
	Authorizations []Authorization `json:"authorizations,omitempty"`
}
type SignatureRequest struct {
	RequestID  string   `json:"request_id"`
	Kind       string   `json:"kind"`
	InputIndex int      `json:"input_index"`
	Pubkey     Bytes    `json:"pubkey"`
	Outpoint   Bytes    `json:"outpoint"`
	Prevout    TxOutput `json:"prevout"`
	ScriptCode Bytes    `json:"script_code"`
	Sighash    uint32   `json:"sighash"`
	Preimage   Bytes    `json:"preimage"`
	Digest     Bytes    `json:"digest"`
}
type Prepared struct {
	Candidate   Bytes              `json:"candidate_sha256d"`
	Transaction Tx                 `json:"transaction"`
	Signatures  []SignatureRequest `json:"signature_requests"`
}
type Result struct {
	Status         string               `json:"status"`
	Detail         string               `json:"detail,omitempty"`
	Profile        string               `json:"profile,omitempty"`
	Capabilities   []string             `json:"capabilities,omitempty"`
	Unsupported    []string             `json:"unsupported,omitempty"`
	Prepared       *Prepared            `json:"prepared,omitempty"`
	Transaction    *Tx                  `json:"transaction,omitempty"`
	TransactionHex Bytes                `json:"transaction_hex,omitempty"`
	TxidWire       Bytes                `json:"txid_wire,omitempty"`
	Next           *Continuation        `json:"next,omitempty"`
	Validation     string               `json:"validation,omitempty"`
	Profiles       []ProfileDescription `json:"profiles,omitempty"`
}

type ProfileDescription struct {
	Profile      string   `json:"profile"`
	Capabilities []string `json:"capabilities"`
	Limitations  []string `json:"limitations"`
}

func fail(detail string) Result { return Result{Status: "InvalidRequest", Detail: detail} }
func Describe() Result {
	return Result{Status: "Description", Profile: Profile,
		Capabilities: []string{"two-p2pkh-inputs", "two-p2pkh-outputs", "forkid-all-0x41", "forkid-single-anyonecanpay-0xc3", "two-step-continuation"},
		Unsupported:  []string{"mosaic", "mosaic-candidate-ref", "business-statement-signatures", "proofs", "incremental-cosigning", "other-sighash-modes"},
		Profiles:     []ProfileDescription{{Profile: Profile, Capabilities: []string{"two-p2pkh-inputs", "two-p2pkh-outputs", "per-input-0x41-or-0xc3"}, Limitations: []string{"hand-written demo", "continuation is not enforced on chain"}}, {Profile: CounterProfile, Capabilities: []string{"instantiate-published-counter-lock", "counter-spend", "forkid-all-0x41"}, Limitations: []string{"fixed-1000-sat-fee", "no-holder-authorization", "not-generated-from-forth", "chain-existence-and-unspent-status-not-verified"}}},
		Validation:   "Hand-written demo, not compiler-generated or Mosaic. Outputs are ordinary P2PKH; continuation is caller-provided and is not enforced by Script. Review all ordered outputs, amounts and fees before signing. Script, signatures, chain acceptance and confirmation require independent validation."}
}

func compact(n int) []byte {
	switch {
	case n < 253:
		return []byte{byte(n)}
	case n <= 65535:
		return binary.LittleEndian.AppendUint16([]byte{253}, uint16(n))
	default:
		return binary.LittleEndian.AppendUint32([]byte{254}, uint32(n))
	}
}
func le32(n uint32) []byte { return binary.LittleEndian.AppendUint32(nil, n) }
func blob(b []byte) []byte { return append(compact(len(b)), b...) }
func serialize(tx Tx) ([]byte, error) {
	if len(tx.Inputs) > 65535 || len(tx.Outputs) > 65535 {
		return nil, fmt.Errorf("too many inputs or outputs")
	}
	raw := append(le32(tx.Version), compact(len(tx.Inputs))...)
	for _, in := range tx.Inputs {
		if len(in.Outpoint) != 36 {
			return nil, fmt.Errorf("parent input outpoint must be 36 bytes")
		}
		raw = append(raw, in.Outpoint...)
		raw = append(raw, blob(in.Script)...)
		raw = append(raw, le32(in.Sequence)...)
	}
	raw = append(raw, compact(len(tx.Outputs))...)
	for _, out := range tx.Outputs {
		if out.Amount > maxMoney {
			return nil, fmt.Errorf("amount exceeds money range")
		}
		raw = binary.LittleEndian.AppendUint64(raw, out.Amount)
		raw = append(raw, blob(out.Lock)...)
	}
	return append(raw, le32(tx.Locktime)...), nil
}
func digest(raw []byte) Bytes { return Hash(Hash(raw)) }
func allPreimage(tx Tx, i int, amount uint64, code []byte) []byte {
	var outs, seqs, prev []byte
	for _, in := range tx.Inputs {
		prev = append(prev, in.Outpoint...)
		seqs = append(seqs, le32(in.Sequence)...)
	}
	for _, out := range tx.Outputs {
		outs = binary.LittleEndian.AppendUint64(outs, out.Amount)
		outs = append(outs, blob(out.Lock)...)
	}
	in := tx.Inputs[i]
	pre := le32(tx.Version)
	pre = append(pre, digest(prev)...)
	pre = append(pre, digest(seqs)...)
	pre = append(pre, in.Outpoint...)
	pre = append(pre, blob(code)...)
	pre = binary.LittleEndian.AppendUint64(pre, amount)
	pre = append(pre, le32(in.Sequence)...)
	pre = append(pre, digest(outs)...)
	pre = append(pre, le32(tx.Locktime)...)
	return append(pre, le32(0x41)...)
}
func singleAnyonePreimage(tx Tx, i int, amount uint64, code []byte) []byte {
	in := tx.Inputs[i]
	out := tx.Outputs[i]
	output := binary.LittleEndian.AppendUint64(nil, out.Amount)
	output = append(output, blob(out.Lock)...)
	pre := le32(tx.Version)
	pre = append(pre, make([]byte, 64)...)
	pre = append(pre, in.Outpoint...)
	pre = append(pre, blob(code)...)
	pre = binary.LittleEndian.AppendUint64(pre, amount)
	pre = append(pre, le32(in.Sequence)...)
	pre = append(pre, digest(output)...)
	pre = append(pre, le32(tx.Locktime)...)
	return append(pre, le32(0xc3)...)
}
func p2pkh(lock []byte) bool {
	return len(lock) == 25 && bytes.Equal(lock[:3], []byte{0x76, 0xa9, 0x14}) && bytes.Equal(lock[23:], []byte{0x88, 0xac})
}
func inputDetails(in Input) (Bytes, TxOutput, error) {
	if in.Vout == nil || uint64(*in.Vout) >= uint64(len(in.Parent.Outputs)) {
		return nil, TxOutput{}, fmt.Errorf("parent vout out of range")
	}
	raw, err := serialize(in.Parent)
	if err != nil {
		return nil, TxOutput{}, err
	}
	out := in.Parent.Outputs[*in.Vout]
	if !p2pkh(out.Lock) {
		return nil, TxOutput{}, fmt.Errorf("only P2PKH previous outputs are supported")
	}
	if len(in.Pubkey) != 33 || (in.Pubkey[0] != 2 && in.Pubkey[0] != 3) || !bytes.Equal(Hash160(in.Pubkey), out.Lock[3:23]) {
		return nil, TxOutput{}, fmt.Errorf("pubkey does not match P2PKH previous output")
	}
	return append(digest(raw), le32(*in.Vout)...), out, nil
}
func Prepare(r Request) Result {
	if r.Profile != Profile {
		return fail("unsupported profile")
	}
	if len(r.Inputs) != 2 || len(r.Outputs) != 2 {
		return fail("profile requires exactly two inputs and two outputs")
	}
	if r.Continuation.Stage != "start" && r.Continuation.Stage != "advance" {
		return fail("unsupported continuation stage")
	}
	if r.Continuation.Stage == "start" && (len(r.Continuation.Predecessor) != 0 || len(r.Continuation.OutputIndices) != 0) {
		return fail("start cannot name a predecessor")
	}
	if r.Continuation.Stage == "advance" && len(r.Continuation.Predecessor) != 32 {
		return fail("advance requires the serialized predecessor txid")
	}
	if r.Continuation.Stage == "advance" && (len(r.Continuation.OutputIndices) != 2 || r.Continuation.OutputIndices[0] != 0 || r.Continuation.OutputIndices[1] != 1) {
		return fail("advance requires predecessor output indices 0 and 1")
	}
	if r.Locktime == nil {
		return fail("locktime must be explicit")
	}
	tx := Tx{Version: 2, Inputs: make([]TxInput, 2), Outputs: make([]TxOutput, 2), Locktime: *r.Locktime}
	var previous [2]TxOutput
	var totalIn, totalOut uint64
	for i, in := range r.Inputs {
		if in.Sequence == nil {
			return fail("input sequence must be explicit")
		}
		if in.Sighash != 0x41 && in.Sighash != 0xc3 {
			return fail("unsupported sighash mode; expected 0x41 or 0xc3")
		}
		outpoint, out, err := inputDetails(in)
		if err != nil {
			return fail(err.Error())
		}
		if r.Continuation.Stage == "advance" && (!bytes.Equal(outpoint[:32], r.Continuation.Predecessor) || *in.Vout != uint32(i)) {
			return fail("advance requires predecessor outputs 0 and 1 in order")
		}
		if i == 1 && bytes.Equal(tx.Inputs[0].Outpoint, outpoint) {
			return fail("duplicate input outpoint")
		}
		if out.Amount > maxMoney-totalIn {
			return fail("total input exceeds money range")
		}
		totalIn += out.Amount
		tx.Inputs[i] = TxInput{Outpoint: outpoint, Script: Bytes{}, Sequence: *in.Sequence}
		previous[i] = out
	}
	for i, out := range r.Outputs {
		if out.Amount == nil {
			return fail("output amount must be explicit")
		}
		if len(out.PubkeyHash) != 20 {
			return fail("P2PKH output pubkey hash must be 20 bytes")
		}
		if *out.Amount > maxMoney-totalOut {
			return fail("total output exceeds money range")
		}
		totalOut += *out.Amount
		lock := append([]byte{0x76, 0xa9, 0x14}, out.PubkeyHash...)
		lock = append(lock, 0x88, 0xac)
		tx.Outputs[i] = TxOutput{Amount: *out.Amount, Lock: lock}
	}
	if totalOut >= totalIn {
		return fail("outputs must leave a positive fee")
	}
	raw, err := serialize(tx)
	if err != nil {
		return fail(err.Error())
	}
	candidate := digest(raw)
	requests := make([]SignatureRequest, 2)
	for i, in := range r.Inputs {
		amount := previous[i].Amount
		preimage := allPreimage(tx, i, amount, previous[i].Lock)
		if in.Sighash == 0xc3 {
			preimage = singleAnyonePreimage(tx, i, amount, previous[i].Lock)
		}
		digestValue := digest(preimage)
		seed := append([]byte("4thgraph/demo-native-signature/v1\x00"), candidate...)
		// This demo re-requests authorization on any input mode change. The
		// unsigned-transaction hash alone does not commit to signature modes.
		for _, slot := range r.Inputs {
			seed = append(seed, le32(slot.Sighash)...)
		}
		seed = append(seed, le32(uint32(i))...)
		seed = append(seed, digestValue...)
		seed = append(seed, in.Pubkey...)
		id := fmt.Sprintf("%x", sha256.Sum256(seed))
		requests[i] = SignatureRequest{RequestID: id, Kind: "native-input-signature", InputIndex: i, Pubkey: in.Pubkey, Outpoint: tx.Inputs[i].Outpoint, Prevout: previous[i], ScriptCode: previous[i].Lock, Sighash: in.Sighash, Preimage: preimage, Digest: digestValue}
	}
	return Result{Status: "Prepared", Profile: Profile, Prepared: &Prepared{Candidate: candidate, Transaction: tx, Signatures: requests}, Validation: "Candidate and parent output are reconstructed; caller must review ordered outputs, amounts and fees. Chain membership, Script and signatures are not verified; continuation is not enforced by P2PKH."}
}
func validDER(sig []byte) bool {
	var s struct{ R, S *big.Int }
	rest, err := asn1.Unmarshal(sig, &s)
	if err != nil || len(rest) != 0 || s.R == nil || s.S == nil || s.R.Sign() <= 0 || s.S.Sign() <= 0 || s.R.BitLen() > 256 || s.S.BitLen() > 256 {
		return false
	}
	canonical, err := asn1.Marshal(s)
	return err == nil && bytes.Equal(canonical, sig)
}
func Complete(r Request) Result {
	current := Prepare(r)
	if current.Status != "Prepared" {
		return current
	}
	if r.Prepared == nil {
		return fail("prepared candidate is required")
	}
	expect, _ := json.Marshal(current.Prepared)
	given, _ := json.Marshal(r.Prepared)
	if !bytes.Equal(expect, given) {
		return fail("prepared candidate differs from reconstructed transaction")
	}
	if len(r.Authorizations) != 2 {
		return fail("exactly two signature authorizations are required")
	}
	signatures := map[string]Bytes{}
	for _, auth := range r.Authorizations {
		if _, ok := signatures[auth.RequestID]; ok {
			return fail("duplicate authorization")
		}
		if !validDER(auth.Signature) {
			return fail("invalid DER signature encoding")
		}
		signatures[auth.RequestID] = auth.Signature
	}
	tx := current.Prepared.Transaction
	for i, req := range current.Prepared.Signatures {
		sig, ok := signatures[req.RequestID]
		if !ok {
			return fail("missing signature for request")
		}
		withMode := append(append(Bytes{}, sig...), byte(req.Sighash))
		tx.Inputs[i].Script = append(Push(withMode), Push(req.Pubkey)...)
	}
	raw, err := serialize(tx)
	if err != nil {
		return fail(err.Error())
	}
	txid := digest(raw)
	result := Result{Status: "Assembled", Profile: Profile, Transaction: &tx, TransactionHex: raw, TxidWire: txid, Validation: "Signature bytes are assembled, not cryptographically checked. Independently validate all inputs and chain status. Continuation is a caller-provided construction policy, not enforced by the P2PKH outputs."}
	if r.Continuation.Stage == "start" {
		result.Next = &Continuation{Stage: "advance", Predecessor: txid, OutputIndices: []uint32{0, 1}}
	} else {
		result.Next = &Continuation{Stage: "finished"}
	}
	return result
}
