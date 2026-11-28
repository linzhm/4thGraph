//go:build wasip1

package workflowabi

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"unsafe"
)

type Bytes []byte

func (b Bytes) MarshalText() ([]byte, error) { return []byte(hex.EncodeToString(b)), nil }
func (b *Bytes) UnmarshalText(text []byte) error {
	raw, err := hex.DecodeString(string(text))
	*b = raw
	return err
}

type TxInput struct {
	Outpoint Bytes  `json:"outpoint"`
	Script   Bytes  `json:"script"`
	Sequence uint32 `json:"sequence"`
}
type TxOutput struct {
	Amount uint64 `json:"amount"`
	Lock   Bytes  `json:"lock"`
}
type Tx struct {
	Version  uint32     `json:"version"`
	Inputs   []TxInput  `json:"inputs"`
	Outputs  []TxOutput `json:"outputs"`
	Locktime uint32     `json:"locktime"`
}

func Hash(data []byte) Bytes { h := sha256.Sum256(data); return h[:] }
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

//go:wasmimport fourthgraph hash160
func hostHash160(data *byte, length uint32, out *byte)
func Hash160(data []byte) Bytes {
	out := make([]byte, 20)
	hostHash160(unsafe.SliceData(data), uint32(len(data)), unsafe.SliceData(out))
	return out
}
