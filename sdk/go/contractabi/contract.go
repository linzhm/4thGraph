// Package contractabi contains the version-one wire types for project contract modules.
package contractabi

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"fmt"
)

type Bytes []byte

func (b Bytes) MarshalText() ([]byte, error) { return []byte(hex.EncodeToString(b)), nil }
func (b *Bytes) UnmarshalText(text []byte) error {
	raw, err := hex.DecodeString(string(text))
	*b = raw
	return err
}

type Output struct {
	Amount uint64 `json:"amount"`
	Lock   Bytes  `json:"lock"`
}
type Prevout struct {
	Outpoint Bytes   `json:"outpoint"`
	Amount   *uint64 `json:"amount"`
	Lock     Bytes   `json:"lock"`
}
type Input struct {
	Outpoint Bytes  `json:"outpoint"`
	Script   Bytes  `json:"script"`
	Sequence uint32 `json:"sequence"`
}
type Tx struct {
	Version  uint32   `json:"version"`
	Inputs   []Input  `json:"inputs"`
	Outputs  []Output `json:"outputs"`
	Locktime uint32   `json:"locktime"`
}
type Request struct {
	Prevout         Prevout   `json:"prevout"`
	Pubkey          Bytes     `json:"pubkey"`
	Transaction     Tx        `json:"transaction"`
	Index           int       `json:"input_index"`
	Path            string    `json:"path"`
	ChronicleActive bool      `json:"chronicle_active,omitempty"`
	Prepared        *Prepared `json:"prepared,omitempty"`
	Authorizations  []Bytes   `json:"authorizations,omitempty"`
}
type Prepared struct {
	Candidate Bytes  `json:"candidate"`
	Outpoint  Bytes  `json:"outpoint"`
	Index     int    `json:"input_index"`
	Path      string `json:"path"`
	Mode      uint32 `json:"mode"`
	Preimage  Bytes  `json:"preimage"`
	Digest    Bytes  `json:"digest"`
	Companion bool   `json:"companion,omitempty"`
}
type Result struct {
	Status     string    `json:"status"`
	Detail     string    `json:"detail,omitempty"`
	Parameters Bytes     `json:"parameters,omitempty"`
	Prepared   *Prepared `json:"prepared,omitempty"`
	Unlock     *Bytes    `json:"unlock,omitempty"`
}

func Fail(status, detail string) Result { return Result{Status: status, Detail: detail} }

func le32(x uint32) []byte { return binary.LittleEndian.AppendUint32(nil, x) }
func le64(x uint64) []byte { return binary.LittleEndian.AppendUint64(nil, x) }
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
func blob(b []byte) []byte      { return append(compact(len(b)), b...) }
func Hash(data []byte) Bytes    { h := sha256.Sum256(data); return h[:] }
func hash256(data []byte) Bytes { return Hash(Hash(data)) }
func Push(data []byte) Bytes {
	var prefix []byte
	switch {
	case len(data) < 76:
		prefix = []byte{byte(len(data))}
	case len(data) < 256:
		prefix = []byte{76, byte(len(data))}
	case len(data) < 65536:
		prefix = binary.LittleEndian.AppendUint16([]byte{77}, uint16(len(data)))
	default:
		prefix = binary.LittleEndian.AppendUint32([]byte{78}, uint32(len(data)))
	}
	return append(prefix, data...)
}

const (
	sighashAll    = 1
	sighashNone   = 2
	sighashSingle = 3
	forkID        = 0x40
	chronicle     = 0x20
	anyoneCanPay  = 0x80
)

// AllPreimage produces ordinary ForkID ALL using the project's path-specific scriptCode.
func AllPreimage(r Request, code Bytes) (*Prepared, error) {
	return SpendPreimage(r, code, nil, forkID|sighashAll)
}

// SpendPreimage prepares a ForkID or Chronicle authorization. An unpaired OTDA
// SINGLE requires an approved ForkID companion scriptCode.
func SpendPreimage(r Request, code, companionCode Bytes, mode uint32) (*Prepared, error) {
	base := mode & 0x1f
	if base < sighashAll || base > sighashSingle || mode > 255 || mode&forkID == 0 {
		return nil, fmt.Errorf("unsupported sighash mode")
	}
	if mode&chronicle != 0 && !r.ChronicleActive {
		return nil, fmt.Errorf("Chronicle authorization requires an active spend context")
	}
	t := r.Transaction
	if r.Prevout.Amount == nil {
		return nil, fmt.Errorf("prevout amount is required")
	}
	amount := *r.Prevout.Amount
	if r.Index < 0 || r.Index >= len(t.Inputs) || !bytes.Equal(t.Inputs[r.Index].Outpoint, r.Prevout.Outpoint) ||
		amount > 2100000000000000 || len(t.Inputs[r.Index].Script) != 0 {
		return nil, fmt.Errorf("input does not spend this prevout or already has a witness")
	}
	raw := append(le32(t.Version), compact(len(t.Inputs))...)
	var outpoints, sequences, outputs []byte
	outputRecords := make([][]byte, len(t.Outputs))
	for _, in := range t.Inputs {
		if len(in.Outpoint) != 36 {
			return nil, fmt.Errorf("expected a 36-byte wire outpoint")
		}
		outpoints = append(outpoints, in.Outpoint...)
		sequences = append(sequences, le32(in.Sequence)...)
		raw = append(raw, in.Outpoint...)
		raw = append(raw, blob(in.Script)...)
		raw = append(raw, le32(in.Sequence)...)
	}
	for index, out := range t.Outputs {
		if out.Amount > 2100000000000000 {
			return nil, fmt.Errorf("output amount exceeds money range")
		}
		outputRecords[index] = append(le64(out.Amount), blob(out.Lock)...)
		outputs = append(outputs, outputRecords[index]...)
	}
	raw = append(raw, compact(len(t.Outputs))...)
	raw = append(raw, outputs...)
	raw = append(raw, le32(t.Locktime)...)
	unpaired := base == sighashSingle && r.Index >= len(t.Outputs)
	companion := mode&chronicle != 0 && unpaired
	var preimage Bytes
	if mode&chronicle != 0 && !companion {
		preimage = otdaPreimage(r, code, outputs, outputRecords, mode)
	} else {
		forkMode := mode
		if companion {
			if len(companionCode) == 0 {
				return nil, fmt.Errorf("unpaired Chronicle SINGLE requires an approved companion")
			}
			code, forkMode = companionCode, mode&^chronicle
		}
		prevoutsHash, sequenceHash, outputsHash := make([]byte, 32), make([]byte, 32), make([]byte, 32)
		if mode&anyoneCanPay == 0 {
			prevoutsHash = hash256(outpoints)
			if base == sighashAll {
				sequenceHash = hash256(sequences)
			}
		}
		if base == sighashAll {
			outputsHash = hash256(outputs)
		} else if base == sighashSingle && !unpaired {
			outputsHash = hash256(outputRecords[r.Index])
		}
		preimage = bytes.Join([][]byte{le32(t.Version), prevoutsHash, sequenceHash, r.Prevout.Outpoint,
			blob(code), le64(amount), le32(t.Inputs[r.Index].Sequence), outputsHash, le32(t.Locktime), le32(forkMode)}, nil)
	}
	return &Prepared{Candidate: Hash(raw), Outpoint: r.Prevout.Outpoint, Index: r.Index, Path: r.Path,
		Mode: mode, Preimage: preimage, Digest: hash256(preimage), Companion: companion}, nil
}

// otdaPreimage receives an already cleaned scriptCode and a paired index for SINGLE.
func otdaPreimage(r Request, code, outputs []byte, outputRecords [][]byte, mode uint32) Bytes {
	t := r.Transaction
	base := mode & 0x1f
	start, end := 0, len(t.Inputs)
	if mode&anyoneCanPay != 0 {
		start, end = r.Index, r.Index+1
	}
	pre := append(le32(t.Version), compact(end-start)...)
	for index := start; index < end; index++ {
		input := t.Inputs[index]
		pre = append(pre, input.Outpoint...)
		var script []byte
		var sequence uint32
		if index == r.Index {
			script, sequence = code, input.Sequence
		} else if base == sighashAll {
			sequence = input.Sequence
		}
		pre = append(pre, blob(script)...)
		pre = append(pre, le32(sequence)...)
	}
	switch base {
	case sighashAll:
		pre = append(pre, compact(len(t.Outputs))...)
		pre = append(pre, outputs...)
	case sighashNone:
		pre = append(pre, 0)
	case sighashSingle:
		pre = append(pre, compact(r.Index+1)...)
		for index := 0; index < r.Index; index++ {
			pre = append(pre, 255, 255, 255, 255, 255, 255, 255, 255, 0)
		}
		pre = append(pre, outputRecords[r.Index]...)
	}
	pre = append(pre, le32(t.Locktime)...)
	return append(pre, le32(mode)...)
}
