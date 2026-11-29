//go:build wasip1

// The reactor packages one compiled lock. Script checks every proof and public input.
package main

import (
	"bytes"
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"slices"

	abi "github.com/linzhm/4thGraph/sdk/go/contractabi"
)

//go:embed template.script
var lock abi.Bytes

//go:embed descriptor.json
var descriptorJSON []byte

const (
	coordinateSize  = 96
	scalarSize      = 48
	fieldPacketSize = 6 * coordinateSize
)

var spec struct {
	Profile       string `json:"profile"`
	ID            string `json:"template_id"`
	BaseModulus   string `json:"base_field_modulus"`
	ScalarModulus string `json:"scalar_field_modulus"`
	Arity         int    `json:"public_input_arity"`
	ScriptHash    string `json:"script_sha256"`
	ScriptLength  int    `json:"script_bytes"`
}

var baseModulus, scalarModulus []byte

type request struct {
	Profile     string `json:"profile"`
	ID          string `json:"template_id"`
	PublicInput string `json:"public_input,omitempty"`
	Residue     string `json:"residue,omitempty"`
	Lock        string `json:"lock,omitempty"`
	Proof       string `json:"proof,omitempty"`
}

type result struct {
	Status      string    `json:"status"`
	ID          string    `json:"template_id,omitempty"`
	PublicInput string    `json:"public_input,omitempty"`
	Lock        abi.Bytes `json:"lock,omitempty"`
	Unlock      abi.Bytes `json:"unlock,omitempty"`
}

func init() {
	if err := json.Unmarshal(descriptorJSON, &spec); err != nil {
		panic(err)
	}
	baseModulus = canonicalHex(spec.BaseModulus, coordinateSize)
	scalarModulus = canonicalHex(spec.ScalarModulus, scalarSize)
	if baseModulus == nil || scalarModulus == nil || spec.Arity != 1 || len(lock) != spec.ScriptLength ||
		hex.EncodeToString(abi.Hash(lock)) != spec.ScriptHash {
		panic("inconsistent compiler bundle")
	}
}

func canonicalHex(text string, size int) []byte {
	if len(text) != size*2 {
		return nil
	}
	raw, err := hex.DecodeString(text)
	if err != nil || hex.EncodeToString(raw) != text {
		return nil
	}
	return raw
}

func belowModulus(littleEndian, modulus []byte) bool {
	bigEndian := slices.Clone(littleEndian)
	slices.Reverse(bigEndian)
	return bytes.Compare(bigEndian, modulus) < 0
}

func fieldPacket(text string) []byte {
	packet := canonicalHex(text, fieldPacketSize)
	if packet == nil {
		return nil
	}
	for offset := 0; offset < fieldPacketSize; offset += coordinateSize {
		if !belowModulus(packet[offset:offset+coordinateSize], baseModulus) {
			return nil
		}
	}
	return packet
}

func nonzero(packet []byte) bool {
	for _, b := range packet {
		if b != 0 {
			return true
		}
	}
	return false
}

func run(op string, n uint32) uint64 {
	var r request
	if !abi.DecodeRequest(n, &r) {
		return abi.EncodeResult(result{Status: "InvalidRequest"})
	}
	if r.Profile != spec.Profile {
		return abi.EncodeResult(result{Status: "UnsupportedProfile"})
	}
	if r.ID != spec.ID || (op != "construct_lock" && !bytes.Equal(canonicalHex(r.Lock, len(lock)), lock)) {
		return abi.EncodeResult(result{Status: "NoMatch"})
	}
	ok := result{ID: spec.ID}
	switch op {
	case "recognize", "construct_lock":
		if r.Proof != "" || r.Residue != "" || r.PublicInput != "" || (op == "construct_lock" && r.Lock != "") {
			return abi.EncodeResult(result{Status: "InvalidRequest"})
		}
		ok.Status = "Match"
		if op == "construct_lock" {
			ok.Status, ok.Lock = "Constructed", lock
		}
	case "assemble_unlock":
		input := canonicalHex(r.PublicInput, scalarSize)
		if input == nil || !belowModulus(input, scalarModulus) {
			return abi.EncodeResult(result{Status: "InvalidPublicInputEncoding"})
		}
		proof := fieldPacket(r.Proof)
		if proof == nil {
			return abi.EncodeResult(result{Status: "InvalidProofEncoding"})
		}
		residue := fieldPacket(r.Residue)
		if !nonzero(residue) {
			return abi.EncodeResult(result{Status: "InvalidResidueEncoding"})
		}
		payload := append(append(input, proof...), residue...)
		ok.Status, ok.PublicInput, ok.Unlock = "Assembled", r.PublicInput, abi.Push(payload)
	}
	return abi.EncodeResult(ok)
}

//go:wasmexport recognize
func recognize(length uint32) uint64 { return run("recognize", length) }

//go:wasmexport construct_lock
func construct(length uint32) uint64 { return run("construct_lock", length) }

//go:wasmexport assemble_unlock
func assemble(length uint32) uint64 { return run("assemble_unlock", length) }

func main() {}
