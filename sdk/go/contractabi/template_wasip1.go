package contractabi

import "encoding/json"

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
func BuildLock(raw []byte, length uint32) uint64 {
	var config TemplateConfig
	if json.Unmarshal(raw, &config) != nil || config.Template == "" || config.Script == nil {
		return EncodeResult(templateResult{Status: "InvalidTemplate", Detail: "missing generated template configuration"})
	}
	var request templateRequest
	if !DecodeRequest(length, &request) {
		return EncodeResult(templateResult{Status: "InvalidRequest", Detail: "invalid JSON request"})
	}
	return EncodeResult(buildTemplate(config, request))
}

func buildTemplate(config TemplateConfig, request templateRequest) templateResult {
	if request.Template != config.Template {
		return templateResult{Status: "UnknownTemplate", Detail: "unapproved template"}
	}
	if request.Params == nil || len(request.Params) != len(config.Slots) {
		return templateResult{Status: "InvalidParameters", Detail: "expected exactly the declared fields"}
	}
	lock := append(Bytes(nil), config.Script...)
	used := make(map[string]bool)
	end := 0
	for _, slot := range config.Slots {
		if slot.Name == "" || used[slot.Name] || slot.Offset < end || slot.Length <= 0 || slot.Offset > len(lock)-slot.Length {
			return templateResult{Status: "InvalidTemplate", Detail: "invalid generated slot"}
		}
		value, exists := request.Params[slot.Name]
		if !exists || len(value) != slot.Length {
			return templateResult{Status: "InvalidParameters", Detail: "missing or incorrectly sized field"}
		}
		used[slot.Name] = true
		end = slot.Offset + slot.Length
		copy(lock[slot.Offset:end], value)
	}
	return templateResult{Status: "Built", Lock: &lock}
}
