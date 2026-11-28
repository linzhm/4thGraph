//go:build wasip1

package workflowabi

import (
	"bytes"
	"crypto/sha256"
	_ "embed"
	"encoding/binary"
	"encoding/json"
	"fmt"
)

// This byte-exact resource is copied from the published v0.1.0 project bundle.
//
//go:embed pels-counter-v0.1.0.script
var counterTemplate []byte

const CounterProfile = "4thgraph.pels-counter-published/1"
const counterCodeHash = "0ea9886c6fc34ac7915e48bef78b6869de20c6bae27c3185c78aef35a444a488"
const counterTemplateHash = "8b757966d492adfadb003bd7e5d0766fa44261d5034da10fed85befd31367917"
const counterFee = uint64(1000)

type CounterRequest struct {
	Profile      string           `json:"profile"`
	Operation    string           `json:"operation"`
	State        *uint32          `json:"state,omitempty"`
	Amount       *uint64          `json:"amount,omitempty"`
	Continuation *Continuation    `json:"continuation,omitempty"`
	Parent       *Tx              `json:"parent,omitempty"`
	Vout         *uint32          `json:"vout,omitempty"`
	Sequence     *uint32          `json:"sequence,omitempty"`
	Locktime     *uint32          `json:"locktime,omitempty"`
	Prepared     *CounterPrepared `json:"prepared,omitempty"`
}
type CounterTemplate struct {
	State          uint32 `json:"state"`
	Amount         uint64 `json:"amount"`
	Script         Bytes  `json:"script_hex"`
	CodeSHA256     string `json:"code_sha256"`
	TemplateSHA256 string `json:"template_sha256"`
}
type CounterPrepared struct {
	Candidate    Bytes    `json:"candidate_sha256d"`
	Transaction  Tx       `json:"transaction"`
	CurrentState uint32   `json:"current_state"`
	NextState    uint32   `json:"next_state"`
	Prevout      TxOutput `json:"prevout"`
	Preimage     Bytes    `json:"preimage"`
	Digest       Bytes    `json:"digest"`
}
type CounterResult struct {
	Status         string           `json:"status"`
	Detail         string           `json:"detail,omitempty"`
	Profile        string           `json:"profile,omitempty"`
	Template       *CounterTemplate `json:"template,omitempty"`
	Prepared       *CounterPrepared `json:"prepared,omitempty"`
	Transaction    *Tx              `json:"transaction,omitempty"`
	TransactionHex Bytes            `json:"transaction_hex,omitempty"`
	TxidWire       Bytes            `json:"txid_wire,omitempty"`
	Next           *Continuation    `json:"next,omitempty"`
	Validation     string           `json:"validation,omitempty"`
}

func counterFail(s string) CounterResult { return CounterResult{Status: "InvalidRequest", Detail: s} }
func validCounterTemplate() bool {
	if len(counterTemplate) != 705 || counterTemplate[0] != 5 || counterTemplate[5] != 0 || counterTemplate[6] != 0xab {
		return false
	}
	return fmt.Sprintf("%x", sha256.Sum256(counterTemplate)) == counterTemplateHash && fmt.Sprintf("%x", sha256.Sum256(counterTemplate[7:])) == counterCodeHash
}
func counterLock(state uint32) []byte {
	lock := append([]byte(nil), counterTemplate...)
	binary.LittleEndian.PutUint32(lock[1:5], state)
	return lock
}
func validCounterLock(lock []byte) bool {
	return len(lock) == 705 && lock[0] == 5 && lock[5] == 0 && lock[6] == 0xab && fmt.Sprintf("%x", sha256.Sum256(lock[7:])) == counterCodeHash
}
func PrepareCounter(r CounterRequest) CounterResult {
	if r.Profile != CounterProfile {
		return counterFail("unsupported profile")
	}
	if !validCounterTemplate() {
		return counterFail("published template bytes do not match pinned profile")
	}
	if r.Operation == "instantiate" {
		if r.State == nil || r.Amount == nil || *r.Amount <= counterFee || *r.Amount > maxMoney {
			return counterFail("state and amount greater than 1000 sats are required")
		}
		if r.Parent != nil || r.Vout != nil || r.Sequence != nil || r.Locktime != nil || r.Continuation != nil || r.Prepared != nil {
			return counterFail("instantiate does not accept spend fields")
		}
		return CounterResult{Status: "Template", Profile: CounterProfile, Template: &CounterTemplate{State: *r.State, Amount: *r.Amount, Script: counterLock(*r.State), CodeSHA256: counterCodeHash, TemplateSHA256: counterTemplateHash}, Validation: "Published PELS template, no holder signature. Instantiation does not establish a chain UTXO or its spendability."}
	}
	if r.Operation != "spend" {
		return counterFail("unknown operation")
	}
	if r.State != nil || r.Amount != nil {
		return counterFail("spend state and amount come from the parent output")
	}
	if r.Parent == nil || r.Vout == nil || r.Sequence == nil || r.Locktime == nil || r.Continuation == nil {
		return counterFail("complete parent, vout, sequence, locktime and continuation are required")
	}
	if uint64(*r.Vout) >= uint64(len(r.Parent.Outputs)) {
		return counterFail("parent vout out of range")
	}
	prev := r.Parent.Outputs[*r.Vout]
	if !validCounterLock(prev.Lock) {
		return counterFail("previous output is not the published counter lock")
	}
	if prev.Amount <= counterFee || prev.Amount > maxMoney {
		return counterFail("previous output must exceed the fixed 1000 sat fee")
	}
	parentBytes, err := serialize(*r.Parent)
	if err != nil {
		return counterFail(err.Error())
	}
	parentID := digest(parentBytes)
	switch r.Continuation.Stage {
	case "start":
		if len(r.Continuation.Predecessor) != 0 || len(r.Continuation.OutputIndices) != 0 {
			return counterFail("start cannot name a predecessor")
		}
	case "advance":
		if !bytes.Equal(r.Continuation.Predecessor, parentID) || len(r.Continuation.OutputIndices) != 1 || r.Continuation.OutputIndices[0] != 0 || *r.Vout != 0 {
			return counterFail("advance requires the specified predecessor output 0")
		}
	default:
		return counterFail("unsupported continuation stage")
	}
	current := binary.LittleEndian.Uint32(prev.Lock[1:5])
	next := current + 1
	tx := Tx{Version: 2, Inputs: []TxInput{{Outpoint: append(parentID, le32(*r.Vout)...), Script: Bytes{}, Sequence: *r.Sequence}},
		Outputs: []TxOutput{{Amount: prev.Amount - counterFee, Lock: counterLock(next)}}, Locktime: *r.Locktime}
	raw, err := serialize(tx)
	if err != nil {
		return counterFail(err.Error())
	}
	pre := allPreimage(tx, 0, prev.Amount, prev.Lock[7:])
	return CounterResult{Status: "Prepared", Profile: CounterProfile, Prepared: &CounterPrepared{Candidate: digest(raw), Transaction: tx, CurrentState: current, NextState: next, Prevout: prev, Preimage: pre, Digest: digest(pre)}, Validation: "Counter lock and transaction fields reconstructed. No owner authorization, and parent existence/unspent status and script acceptance require independent verification."}
}
func CompleteCounter(r CounterRequest) CounterResult {
	if r.Operation != "spend" {
		return counterFail("complete only supports spend")
	}
	cur := PrepareCounter(r)
	if cur.Status != "Prepared" {
		return cur
	}
	if r.Prepared == nil {
		return counterFail("prepared candidate is required")
	}
	a, _ := json.Marshal(cur.Prepared)
	b, _ := json.Marshal(r.Prepared)
	if !bytes.Equal(a, b) {
		return counterFail("prepared candidate differs from reconstructed transaction")
	}
	tx := cur.Prepared.Transaction
	tx.Inputs[0].Script = Push(cur.Prepared.Preimage)
	raw, err := serialize(tx)
	if err != nil {
		return counterFail(err.Error())
	}
	txid := digest(raw)
	next := Continuation{Stage: "advance", Predecessor: txid, OutputIndices: []uint32{0}}
	if tx.Outputs[0].Amount <= counterFee {
		next = Continuation{Stage: "exhausted"}
	}
	return CounterResult{Status: "Assembled", Profile: CounterProfile, Transaction: &tx, TransactionHex: raw, TxidWire: txid, Next: &next, Validation: "Witness assembled, not independently verified. No holder authorization; UTXO existence, unspent status and Script acceptance require independent verification."}
}
