//go:build wasip1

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
var descriptor []byte

const (
	profile          = "groth16-bw6-761-runtime-1-residue-no-commitments-v1"
	scalarBytes      = 48
	limbBytes        = 96
	fieldPacketBytes = 6 * limbBytes
)

var baseModulus, scalarModulus, templateConfig []byte

func init() {
	var spec struct {
		Profile       string `json:"profile"`
		ID            string `json:"template_id"`
		BaseModulus   string `json:"base_field_modulus"`
		ScalarModulus string `json:"scalar_field_modulus"`
		Arity         int    `json:"public_input_arity"`
		ScriptHash    string `json:"script_sha256"`
		ScriptBytes   int    `json:"script_bytes"`
	}
	if json.Unmarshal(descriptor, &spec) != nil || spec.Profile != profile || spec.Arity != 1 ||
		len(lock) != spec.ScriptBytes || hex.EncodeToString(abi.Hash(lock)) != spec.ScriptHash {
		panic("inconsistent BW6-761 compiler bundle")
	}
	baseModulus = littleEndianModulus(spec.BaseModulus, limbBytes)
	scalarModulus = littleEndianModulus(spec.ScalarModulus, scalarBytes)
	var err error
	templateConfig, err = json.Marshal(abi.TemplateConfig{Template: spec.Profile + "@" + spec.ID, Script: lock})
	if err != nil {
		panic(err)
	}
}

func littleEndianModulus(encoded string, size int) []byte {
	modulus, err := hex.DecodeString(encoded)
	if err != nil || len(modulus) != size {
		panic("invalid compiler modulus")
	}
	slices.Reverse(modulus)
	return modulus
}

func belowModulus(value, modulus []byte) bool {
	for i := len(value) - 1; i >= 0; i-- {
		if value[i] != modulus[i] {
			return value[i] < modulus[i]
		}
	}
	return false
}

func validPacket(packet []byte) bool {
	if len(packet) != scalarBytes+2*fieldPacketBytes || !belowModulus(packet[:scalarBytes], scalarModulus) {
		return false
	}
	for offset := scalarBytes; offset < len(packet); offset += limbBytes {
		if !belowModulus(packet[offset:offset+limbBytes], baseModulus) {
			return false
		}
	}
	for _, b := range packet[scalarBytes+fieldPacketBytes:] {
		if b != 0 {
			return true
		}
	}
	return false
}

type project struct{}

func (project) Recognize(r abi.Request) abi.Result {
	if !bytes.Equal(lock, r.Prevout.Lock) {
		return abi.Fail("NoMatch", "prevout lock differs from the compiled template")
	}
	return abi.Result{Status: "Match"}
}

func (project) Prepare(r abi.Request) abi.Result {
	if r.Path != "verify" {
		return abi.Fail("UnsupportedPath", "expected verify path")
	}
	prepared, err := abi.AllPreimage(r, lock)
	if err != nil {
		return abi.Fail("CandidateMismatch", err.Error())
	}
	return abi.Result{Status: "Prepared", Prepared: prepared}
}

func (project) Assemble(r abi.Request, _ *abi.Prepared) abi.Result {
	if len(r.Authorizations) != 1 || !validPacket(r.Authorizations[0]) {
		return abi.Fail("InvalidWitnessEncoding", "expected one canonical BW6-761 proof packet")
	}
	witness := abi.Push(r.Authorizations[0])
	return abi.Result{Status: "Assembled", Unlock: &witness}
}

//go:wasmexport build_lock
func buildLock(length uint32) uint64 { return abi.BuildLock(templateConfig, length) }

//go:wasmexport recognize
func recognize(length uint32) uint64 { return abi.Run(project{}, "recognize", length) }

//go:wasmexport prepare_spend
func prepare(length uint32) uint64 { return abi.Run(project{}, "prepare_spend", length) }

//go:wasmexport assemble_unlock
func assemble(length uint32) uint64 { return abi.Run(project{}, "assemble_unlock", length) }

func main() {}
