// WASI adapter for the fixed-VK BLS12-377 verifier template.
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

const (
	fieldBytes  = 48
	scalarBytes = 32
	claimBytes  = 22 * fieldBytes // Proof and hint, followed by the affine VK_x claim.
)

var desc struct {
	Profile     string `json:"profile"`
	ID          string `json:"template_id"`
	KeyHash     string `json:"vk_sha256"`
	Arity       int    `json:"public_arity"`
	Codec       string `json:"public_codec"`
	PacketBytes int    `json:"packet_bytes"`
	FpModulus   string `json:"fp_modulus_le"`
	FrModulus   string `json:"fr_modulus_le"`
}

type request map[string]string

// Decode exact field names without allowing duplicate bindings or nulls.
func (r *request) UnmarshalJSON(data []byte) error {
	decoder := json.NewDecoder(bytes.NewReader(data))
	open, err := decoder.Token()
	if err != nil || open != json.Delim('{') {
		return fmt.Errorf("expected a proof template request object")
	}
	out := request{}
	for decoder.More() {
		key, err := decoder.Token()
		if err != nil {
			return err
		}
		name := key.(string)
		if _, exists := out[name]; exists {
			return fmt.Errorf("duplicate template field %q", name)
		}
		value, err := decoder.Token()
		field, ok := value.(string)
		if err != nil || !ok {
			return fmt.Errorf("expected a string for template field %q", name)
		}
		out[name] = field
	}
	_, err = decoder.Token()
	*r = out
	return err
}

func (r request) only(fields ...string) bool {
	for name := range r {
		if !slices.Contains(fields, name) {
			return false
		}
	}
	return true
}

type result struct {
	Status   string             `json:"status"`
	Template json.RawMessage    `json:"template,omitempty"`
	Lock     *contractabi.Bytes `json:"lock,omitempty"`
	Unlock   *contractabi.Bytes `json:"unlock,omitempty"`
}

var fpModulus, frModulus []byte

func canonicalHex(s string) ([]byte, bool) {
	data, err := hex.DecodeString(s)
	return data, err == nil && hex.EncodeToString(data) == s
}

func matchLock(s string) bool {
	provided, ok := canonicalHex(s)
	return ok && bytes.Equal(lock, provided)
}

func validLimbs(data, modulus []byte) bool {
	for limb := range slices.Chunk(data, len(modulus)) {
		cmp := 0
		for i := len(modulus) - 1; i >= 0 && cmp == 0; i-- {
			cmp = int(limb[i]) - int(modulus[i])
		}
		if cmp >= 0 {
			return false
		}
	}
	return true
}

func recognize(r request) result {
	if !r.only("profile", "template_id", "lock") {
		return result{Status: "InvalidRequest"}
	}
	if !matchLock(r["lock"]) || (r["profile"] != "" && r["profile"] != desc.Profile) ||
		(r["template_id"] != "" && r["template_id"] != desc.ID) {
		return result{Status: "TemplateMismatch"}
	}
	return result{Status: "Match", Template: template}
}

func construct(r request) result {
	if !r.only("profile", "template_id", "vk_sha256") {
		return result{Status: "InvalidRequest"}
	}
	if r["profile"] != desc.Profile || r["template_id"] != desc.ID || r["vk_sha256"] != desc.KeyHash {
		return result{Status: "TemplateMismatch"}
	}
	raw := contractabi.Bytes(lock)
	return result{Status: "Constructed", Template: template, Lock: &raw}
}

func assemble(r request) result {
	if !r.only("profile", "template_id", "lock", "packet") {
		return result{Status: "InvalidRequest"}
	}
	if r["profile"] != desc.Profile || r["template_id"] != desc.ID || !matchLock(r["lock"]) {
		return result{Status: "TemplateMismatch"}
	}
	packet, ok := canonicalHex(r["packet"])
	if !ok || len(packet) != desc.PacketBytes || !validLimbs(packet[:claimBytes], fpModulus) ||
		!validLimbs(packet[claimBytes:], frModulus) {
		return result{Status: "InvalidWitnessEncoding"}
	}
	witness := contractabi.Push(packet)
	return result{Status: "Assembled", Template: template, Unlock: &witness}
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
	var fpOK, frOK bool
	fpModulus, fpOK = canonicalHex(desc.FpModulus)
	frModulus, frOK = canonicalHex(desc.FrModulus)
	if !fpOK || !frOK || len(fpModulus) != fieldBytes || len(frModulus) != scalarBytes ||
		desc.Arity < 1 || desc.Arity > 8 || desc.Codec != "unsigned-fr-le32" ||
		desc.PacketBytes != claimBytes+desc.Arity*scalarBytes || len(lock) == 0 {
		panic("invalid embedded fixed-VK proof template")
	}
}

func main() {}
