//go:build wasip1

package main

import (
	"bytes"
	_ "embed"
	"encoding/binary"

	abi "github.com/linzhm/4thGraph/sdk/go/contractabi"
)

//go:embed template.script
var lock abi.Bytes

//go:embed template-id.txt
var templateID string

//go:embed public-inputs.bin
var publicInputs abi.Bytes

const (
	profile        = "goldilocks-running-sum-indexed-v1"
	path           = "verify"
	goldilocks     = uint64(0xffffffff00000001)
	baseBytes      = 8
	extensionBytes = 2 * baseBytes
	digestBytes    = 32
	ldeLog         = 7
	friRounds      = 4
	queries        = 64
	packetBytes    = 73008
)

type project struct{}

func (project) Recognize(r abi.Request) abi.Result {
	if !bytes.Equal(lock, r.Prevout.Lock) {
		return abi.Fail("NoMatch", "prevout lock differs from the approved running-sum verifier")
	}
	return abi.Result{Status: "Match", Parameters: publicInputs}
}

func (project) Prepare(r abi.Request) abi.Result {
	if r.Path != path {
		return abi.Fail("UnsupportedPath", "expected verify path")
	}
	prepared, err := abi.AllPreimage(r, lock)
	if err != nil {
		return abi.Fail("CandidateMismatch", err.Error())
	}
	return abi.Result{Status: "Prepared", Prepared: prepared}
}

func canonicalPacket(packet []byte) bool {
	const nodes = queries * (2*ldeLog + 6 + 5 + 4 + 3)
	if len(packet) < 2 {
		return false
	}
	count := int(binary.LittleEndian.Uint16(packet))
	if count < 1 || count > nodes || len(packet) != 2+count*digestBytes+packetBytes-nodes*(digestBytes-2) {
		return false
	}
	cursor := 2 + count*digestBytes + (2+friRounds)*digestBytes
	seen := make(map[[digestBytes]byte]bool, count)
	for i := range count {
		start := 2 + i*digestBytes
		digest := [digestBytes]byte(packet[start : start+digestBytes])
		if seen[digest] {
			return false
		}
		seen[digest] = true
	}
	next := 0
	read := func(fieldBytes, pathDigests int) bool {
		for end := cursor + fieldBytes; cursor < end; cursor += baseBytes {
			if binary.LittleEndian.Uint64(packet[cursor:cursor+baseBytes]) >= goldilocks {
				return false
			}
		}
		for range pathDigests {
			index := int(binary.LittleEndian.Uint16(packet[cursor : cursor+2]))
			cursor += 2
			if index >= count || index > next {
				return false
			}
			if index == next {
				next++
			}
		}
		return true
	}
	if !read(7*extensionBytes, 0) { // Local and next trace, quotient, final constant.
		return false
	}
	for range queries {
		// Reciprocal and trace row, followed separately by the quotient row.
		if !read(2*extensionBytes, ldeLog) || !read(extensionBytes, ldeLog) {
			return false
		}
		for round := range friRounds {
			if !read(extensionBytes, ldeLog-round-1) {
				return false
			}
		}
	}
	return cursor == len(packet) && next == count
}

func (project) BuildScriptSig(r abi.Request, _ *abi.Prepared) abi.Result {
	if len(r.Authorizations) != 1 || !canonicalPacket(r.Authorizations[0]) {
		return abi.Fail("InvalidWitnessEncoding", "expected one canonical indexed Goldilocks running-sum packet")
	}
	witness := abi.Push(r.Authorizations[0])
	return abi.Result{Status: "Built", ScriptSig: &witness}
}

//go:wasmexport build_script_pubkey
func buildScriptPubkey(length uint32) uint64 {
	return abi.BuildScriptPubkey(abi.TemplateConfig{Template: profile + "@" + templateID, Script: lock}, length)
}

//go:wasmexport recognize
func recognize(length uint32) uint64 { return abi.Run(project{}, "recognize", length) }

//go:wasmexport prepare_spend
func prepareSpend(length uint32) uint64 { return abi.Run(project{}, "prepare_spend", length) }

//go:wasmexport build_script_sig
func buildScriptSig(length uint32) uint64 { return abi.BuildScriptSig(project{}, length) }

func main() {}
