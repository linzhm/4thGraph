package main

import (
	"bytes"
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"slices"

	"github.com/linzhm/4thGraph/sdk/go/contractabi"
)

//go:embed template.script
var lock []byte

//go:embed template.json
var template []byte

const fieldBytes = 48

type descriptor struct {
	Profile     string   `json:"profile"`
	ID          string   `json:"template_id"`
	KeyHash     string   `json:"vk_sha256"`
	Public      []string `json:"public"`
	PacketBytes int      `json:"packet_bytes"`
	Modulus     string   `json:"fp_modulus_le"`
}

type request struct {
	Profile string   `json:"profile,omitempty"`
	ID      string   `json:"template_id,omitempty"`
	KeyHash string   `json:"vk_sha256,omitempty"`
	Public  []string `json:"public,omitempty"`
	Lock    string   `json:"lock,omitempty"`
	Packet  string   `json:"packet,omitempty"`
}

// Require literal field names and reject duplicate fields before checking bindings.
func (r *request) UnmarshalJSON(data []byte) error {
	decoder := json.NewDecoder(bytes.NewReader(data))
	open, err := decoder.Token()
	if err != nil || open != json.Delim('{') {
		return fmt.Errorf("expected a proof template request object")
	}
	fields := map[string]any{
		"profile": &r.Profile, "template_id": &r.ID, "vk_sha256": &r.KeyHash,
		"public": &r.Public, "lock": &r.Lock, "packet": &r.Packet,
	}
	for decoder.More() {
		name, err := decoder.Token()
		if err != nil {
			return err
		}
		field := name.(string) // The decoder requires object keys to be strings.
		target, ok := fields[field]
		if !ok {
			return fmt.Errorf("unknown or duplicate proof template field %q", field)
		}
		delete(fields, field)
		if err := decoder.Decode(target); err != nil {
			return err
		}
	}
	_, err = decoder.Token()
	return err
}

type result struct {
	Status   string             `json:"status"`
	Template json.RawMessage    `json:"template,omitempty"`
	Lock     *contractabi.Bytes `json:"lock,omitempty"`
	Unlock   *contractabi.Bytes `json:"unlock,omitempty"`
}

var desc descriptor
var modulus []byte

func canonicalHex(s string) ([]byte, bool) {
	data, err := hex.DecodeString(s)
	return data, err == nil && hex.EncodeToString(data) == s
}

func matchLock(s string) bool {
	provided, ok := canonicalHex(s)
	return ok && bytes.Equal(lock, provided)
}

func lessThanModulus(limb []byte) bool {
	for i := fieldBytes - 1; i >= 0; i-- {
		if limb[i] != modulus[i] {
			return limb[i] < modulus[i]
		}
	}
	return false
}

func accept(status string) result {
	return result{Status: status, Template: json.RawMessage(template)}
}

func bound(r request) bool {
	return r.Profile == desc.Profile && r.ID == desc.ID
}

func recognize(r request) result {
	if !matchLock(r.Lock) || (r.Profile != "" && r.Profile != desc.Profile) || (r.ID != "" && r.ID != desc.ID) {
		return result{Status: "TemplateMismatch"}
	}
	if r.KeyHash != "" || r.Public != nil || r.Packet != "" {
		return result{Status: "InvalidRequest"}
	}
	return accept("Match")
}

func construct(r request) result {
	if !bound(r) || r.KeyHash != desc.KeyHash || r.Public == nil || !slices.Equal(r.Public, desc.Public) {
		return result{Status: "TemplateMismatch"}
	}
	if r.Lock != "" || r.Packet != "" {
		return result{Status: "InvalidRequest"}
	}
	out := accept("Constructed")
	raw := contractabi.Bytes(lock)
	out.Lock = &raw
	return out
}

func assemble(r request) result {
	if !bound(r) || !matchLock(r.Lock) {
		return result{Status: "TemplateMismatch"}
	}
	if r.KeyHash != "" || r.Public != nil {
		return result{Status: "InvalidRequest"}
	}
	packet, ok := canonicalHex(r.Packet)
	if !ok || len(packet) != desc.PacketBytes {
		return result{Status: "InvalidWitnessEncoding"}
	}
	for limb := range slices.Chunk(packet, fieldBytes) {
		if !lessThanModulus(limb) {
			return result{Status: "InvalidWitnessEncoding"}
		}
	}
	out := accept("Assembled")
	witness := contractabi.Push(packet)
	out.Unlock = &witness
	return out
}

//go:wasmexport recognize
func recognizeABI(length uint32) uint64 {
	return contractabi.RunJSON(length, request{}, result{Status: "InvalidRequest"}, recognize)
}

//go:wasmexport construct_lock
func constructABI(length uint32) uint64 {
	return contractabi.RunJSON(length, request{}, result{Status: "InvalidRequest"}, construct)
}

//go:wasmexport assemble_unlock
func assembleABI(length uint32) uint64 {
	return contractabi.RunJSON(length, request{}, result{Status: "InvalidRequest"}, assemble)
}

func init() {
	if err := json.Unmarshal(template, &desc); err != nil {
		panic(err)
	}
	var ok bool
	modulus, ok = canonicalHex(desc.Modulus)
	if !ok || len(modulus) != fieldBytes || desc.PacketBytes != 20*fieldBytes || len(lock) == 0 {
		panic("invalid embedded proof template")
	}
}

func main() {}
