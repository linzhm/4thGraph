package contractabi

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"io"
	"unsafe"
)

// TemplateConfig is generated from the same validated template and slot data
// used to build the package. Slots are fixed-width raw hexadecimal bytes.
type TemplateConfig struct {
	Template string         `json:"template"`
	Script   Bytes          `json:"script"`
	Slots    []TemplateSlot `json:"slots"`
}
type TemplateSlot struct {
	Name   string `json:"name"`
	Offset int    `json:"offset"`
	Length int    `json:"length"`
}
type templateRequest struct {
	Template string           `json:"template"`
	Params   map[string]Bytes `json:"params"`
}
type templateResult struct {
	Status string `json:"status"`
	Detail string `json:"detail,omitempty"`
	Lock   *Bytes `json:"lock,omitempty"`
}

// BuildLock is an optional v1 operation; it does not alter Run's three methods.
func BuildLock(configHex string, length uint32) uint64 {
	result := templateResult{Status: "InvalidRequest", Detail: "invalid JSON request"}
	var config TemplateConfig
	raw, err := hex.DecodeString(configHex)
	if err != nil || json.Unmarshal(raw, &config) != nil || config.Template == "" || config.Script == nil {
		result = templateResult{Status: "InvalidTemplate", Detail: "missing generated template configuration"}
	} else if length == uint32(len(input)) && length > 0 {
		var request templateRequest
		reader := json.NewDecoder(bytes.NewReader(input))
		reader.DisallowUnknownFields()
		if reader.Decode(&request) == nil && reader.Decode(&struct{}{}) == io.EOF {
			switch {
			case request.Template != config.Template:
				result = templateResult{Status: "UnknownTemplate", Detail: "unapproved template"}
			case len(request.Params) != len(config.Slots):
				result = templateResult{Status: "InvalidParameters", Detail: "expected exactly the declared fields"}
			default:
				lock := append(Bytes(nil), config.Script...)
				used := make(map[string]bool)
				end := 0
				result = templateResult{Status: "Built", Lock: &lock}
				for _, slot := range config.Slots {
					v, exists := request.Params[slot.Name]
					if slot.Name == "" || used[slot.Name] || slot.Offset < end || slot.Length <= 0 || slot.Offset > len(lock)-slot.Length {
						result = templateResult{Status: "InvalidTemplate", Detail: "invalid generated slot"}
						break
					}
					if !exists || len(v) != slot.Length {
						result = templateResult{Status: "InvalidParameters", Detail: "missing or incorrectly sized field"}
						break
					}
					used[slot.Name] = true
					copy(lock[slot.Offset:slot.Offset+slot.Length], v)
					end = slot.Offset + slot.Length
				}
			}
		}
	}
	output, _ = json.Marshal(result)
	return uint64(uintptr(unsafe.Pointer(unsafe.SliceData(output))))<<32 | uint64(len(output))
}
