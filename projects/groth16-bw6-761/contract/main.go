//go:build wasip1

// The reactor packages the compiler artifact and turns a proof packet into a push.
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

type descriptor struct {
	Profile      string `json:"profile"`
	ID           string `json:"template_id"`
	PublicInput  string `json:"public_input"`
	BaseModulus  string `json:"base_field_modulus"`
	ScriptHash   string `json:"script_sha256"`
	ScriptLength int    `json:"script_bytes"`
}

type request struct {
	Profile     string `json:"profile"`
	ID          string `json:"template_id"`
	PublicInput string `json:"public_input,omitempty"`
	Lock        string `json:"lock,omitempty"`
	Proof       string `json:"proof,omitempty"`
}

type result struct {
	Status     string    `json:"status"`
	ID         string    `json:"template_id,omitempty"`
	Parameters string    `json:"public_input,omitempty"`
	Lock       abi.Bytes `json:"lock,omitempty"`
	Unlock     abi.Bytes `json:"unlock,omitempty"`
}

const coordinateSize = 96
const packetSize = 6 * coordinateSize

var spec descriptor
var modulus []byte

func init() {
	if err := json.Unmarshal(descriptorJSON, &spec); err != nil {
		panic(err)
	}
	modulus = canonicalHex(spec.BaseModulus, coordinateSize)
	if modulus == nil || len(lock) != spec.ScriptLength ||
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

func coordinateRange(packet []byte) bool {
	for offset := 0; offset < len(packet); offset += coordinateSize {
		var coordinate [coordinateSize]byte
		copy(coordinate[:], packet[offset:offset+coordinateSize])
		slices.Reverse(coordinate[:])
		if bytes.Compare(coordinate[:], modulus) >= 0 {
			return false
		}
	}
	return true
}

func run(op string, n uint32) uint64 {
	var r request
	if !abi.DecodeRequest(n, &r) {
		return abi.EncodeResult(result{Status: "InvalidRequest"})
	}
	if r.Profile != spec.Profile {
		return abi.EncodeResult(result{Status: "UnsupportedProfile"})
	}
	if r.ID != spec.ID {
		return abi.EncodeResult(result{Status: "NoMatch"})
	}
	if op != "construct_lock" && !bytes.Equal(canonicalHex(r.Lock, len(lock)), lock) {
		return abi.EncodeResult(result{Status: "NoMatch"})
	}
	ok := result{ID: spec.ID, Parameters: spec.PublicInput}
	switch op {
	case "recognize":
		if r.Proof != "" || (r.PublicInput != "" && r.PublicInput != spec.PublicInput) {
			return abi.EncodeResult(result{Status: "InvalidRequest"})
		}
		ok.Status = "Match"
	case "construct_lock":
		if r.Lock != "" || r.Proof != "" {
			return abi.EncodeResult(result{Status: "InvalidRequest"})
		}
		if r.PublicInput != spec.PublicInput {
			return abi.EncodeResult(result{Status: "StatementMismatch"})
		}
		ok.Status, ok.Lock = "Constructed", lock
	case "assemble_unlock":
		if r.PublicInput != spec.PublicInput {
			return abi.EncodeResult(result{Status: "StatementMismatch"})
		}
		packet := canonicalHex(r.Proof, packetSize)
		if packet == nil || !coordinateRange(packet) {
			return abi.EncodeResult(result{Status: "InvalidProofEncoding"})
		}
		ok.Status, ok.Unlock = "Assembled", abi.Push(packet)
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
