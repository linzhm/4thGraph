package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math/big"
	"os"
	"path/filepath"

	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/std/math/emulated"
)

// Only raw records are loaded. Their labels select candidate slots; CheckTransactions
// independently constrains every outpoint and output index against the corresponding bytes.
type flatRawPacket struct {
	Transactions map[string]string `json:"transactions"`
}

type witnessOutpoint struct {
	id    [32]byte // Direct SHA256d digest, as serialized in an input.
	index uint32
}

type witnessTxOut struct {
	satoshis uint64
	script   []byte
}

type witnessTx struct {
	id      [32]byte
	inputs  []witnessOutpoint
	outputs []witnessTxOut
}

// This fixture's wire profile uses a one-byte CompactSize for every count and script.
func readShortSize(r *bytes.Reader) (int, error) {
	n, err := r.ReadByte()
	if err != nil || n >= 0xfd {
		return 0, fmt.Errorf("expected one-byte CompactSize")
	}
	return int(n), nil
}

func readShortScript(r *bytes.Reader) ([]byte, error) {
	n, err := readShortSize(r)
	if err != nil || n > r.Len() {
		return nil, fmt.Errorf("short or noncanonical script field")
	}
	script := make([]byte, n)
	_, err = r.Read(script)
	return script, err
}

func decodeWitnessTx(raw []byte) (witnessTx, error) {
	first := sha256.Sum256(raw)
	tx := witnessTx{id: sha256.Sum256(first[:])}
	if len(raw) < 10 {
		return tx, fmt.Errorf("short transaction")
	}
	// The four-byte version and locktime remain in c.Raw and its txid.
	r := bytes.NewReader(raw[4 : len(raw)-4])
	n, err := readShortSize(r)
	if err != nil {
		return tx, err
	}
	for range n {
		var point witnessOutpoint
		if r.Len() < 36 {
			return tx, fmt.Errorf("truncated prevout")
		}
		r.Read(point.id[:])
		binary.Read(r, binary.LittleEndian, &point.index)
		if _, err := readShortScript(r); err != nil {
			return tx, err
		}
		if r.Len() < 4 {
			return tx, fmt.Errorf("truncated sequence")
		}
		r.Seek(4, 1)
		tx.inputs = append(tx.inputs, point)
	}
	n, err = readShortSize(r)
	if err != nil {
		return tx, err
	}
	for range n {
		var out witnessTxOut
		if err := binary.Read(r, binary.LittleEndian, &out.satoshis); err != nil {
			return tx, err
		}
		out.script, err = readShortScript(r)
		if err != nil {
			return tx, err
		}
		tx.outputs = append(tx.outputs, out)
	}
	if r.Len() != 0 {
		return tx, fmt.Errorf("trailing output data")
	}
	return tx, nil
}

func compressedWitnessOwner(script []byte) ([]byte, error) {
	if (len(script) != 119 && len(script) != 35) || script[len(script)-35] != 0x21 || script[len(script)-1] != 0xac {
		return nil, fmt.Errorf("expected compressed P2PK suffix")
	}
	return script[len(script)-34 : len(script)-1], nil
}

func witnessY(out witnessTxOut) (emulated.Element[emulated.Secp256k1Fp], error) {
	var zero emulated.Element[emulated.Secp256k1Fp]
	key, err := compressedWitnessOwner(out.script)
	if err != nil {
		return zero, err
	}
	return compressedY(key)
}

func compressedY(key []byte) (emulated.Element[emulated.Secp256k1Fp], error) {
	var zero emulated.Element[emulated.Secp256k1Fp]
	if len(key) != 33 {
		return zero, fmt.Errorf("expected 33-byte SEC1 point")
	}
	var modulus emulated.Secp256k1Fp
	p := modulus.Modulus()
	x := new(big.Int).SetBytes(key[1:])
	if (key[0] != 2 && key[0] != 3) || x.Cmp(p) >= 0 {
		return zero, fmt.Errorf("noncanonical SEC1 point")
	}
	rhs := new(big.Int).Exp(x, big.NewInt(3), p)
	rhs.Add(rhs, big.NewInt(7)).Mod(rhs, p)
	y := new(big.Int).ModSqrt(rhs, p)
	if y == nil {
		return zero, fmt.Errorf("compressed owner has no curve point")
	}
	if y.Bit(0) != uint(key[0]&1) {
		y.Sub(p, y)
	}
	return emulated.ValueOf[emulated.Secp256k1Fp](y), nil
}

func loadFlat(path string, stage string, vout int) (*FlatCircuit, error) {
	labels := []string{"anchor", "mint_a", "mint_b", "merge"}
	switch stage {
	case "merge":
	case "next":
		labels = append(labels, "next")
	case "roll":
		labels = append(labels, "next", "roll")
	default:
		return nil, fmt.Errorf("unsupported history stage %q", stage)
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var packet flatRawPacket
	if err := json.Unmarshal(data, &packet); err != nil {
		return nil, err
	}
	// The archived extension preserves the original five transactions verbatim.
	// Also accept a single candidate packet containing all six raw records.
	if stage == "roll" && packet.Transactions["roll"] == "" {
		extra, err := os.ReadFile(filepath.Join(filepath.Dir(path), "extension.json"))
		if err != nil {
			return nil, err
		}
		var extension struct {
			Reference string `json:"reference_sha256"`
			Roll      string `json:"roll_hex"`
		}
		if err := json.Unmarshal(extra, &extension); err != nil {
			return nil, err
		}
		if extension.Reference != checksum(data) || extension.Roll == "" || packet.Transactions == nil {
			return nil, fmt.Errorf("extension does not identify this reference packet")
		}
		packet.Transactions["roll"] = extension.Roll
	}
	c := &FlatCircuit{}
	var history []witnessTx
	outputs := make(map[witnessOutpoint]witnessTxOut)
	consumed := make(map[witnessOutpoint]bool)
	for i, label := range labels {
		raw, err := hex.DecodeString(packet.Transactions[label])
		if err != nil {
			return nil, fmt.Errorf("%s raw hex: %w", label, err)
		}
		tx, err := decodeWitnessTx(raw)
		if err != nil {
			return nil, fmt.Errorf("%s: %w", label, err)
		}
		if i > 0 {
			for _, point := range tx.inputs {
				prev, ok := outputs[point]
				if !ok || consumed[point] {
					return nil, fmt.Errorf("%s references missing or repeated prevout", label)
				}
				y, err := witnessY(prev)
				if err != nil {
					return nil, err
				}
				c.OwnerY = append(c.OwnerY, y)
				consumed[point] = true
			}
		}
		for j, out := range tx.outputs {
			outputs[witnessOutpoint{tx.id, uint32(j)}] = out
		}
		wire := make([]frontend.Variable, len(raw))
		for j, b := range raw {
			wire[j] = b
		}
		c.Raw = append(c.Raw, wire)
		history = append(history, tx)
	}
	// Remaining token outputs have a public key but no descendant signature in this prefix.
	// The circuit checks their curve membership using a separate Y witness per output.
	for _, tx := range history[1:] {
		for j, out := range tx.outputs {
			if !consumed[witnessOutpoint{tx.id, uint32(j)}] {
				y, err := witnessY(out)
				if err != nil {
					return nil, err
				}
				c.OutputY = append(c.OutputY, y)
			}
		}
	}
	target := history[len(history)-1]
	if vout < 0 || vout >= len(target.outputs) {
		return nil, fmt.Errorf("target vout %d absent", vout)
	}
	out := target.outputs[vout]
	if len(out.script) != 119 {
		return nil, fmt.Errorf("target is outside token output grammar")
	}
	key, err := compressedWitnessOwner(out.script)
	if err != nil {
		return nil, err
	}
	for i := range c.Anchor {
		c.Anchor[i], c.TargetTxID[i], c.Asset[i] = history[0].id[i], target.id[i], out.script[39+i]
	}
	for i, b := range key {
		c.Owner[i] = b
	}
	c.TargetVout = vout
	c.Amount = binary.LittleEndian.Uint64(out.script[71:79])
	c.Revision = binary.LittleEndian.Uint32(out.script[79:83])
	c.Satoshis = out.satoshis
	return c, nil
}
