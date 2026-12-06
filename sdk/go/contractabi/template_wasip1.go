package contractabi

// TemplateConfig is generated from the same validated template and slot data
// used to build the package. Slots are fixed-width raw hexadecimal bytes.
type TemplateConfig struct {
	Template string         `json:"template"`
	Script   Bytes          `json:"-"`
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
	Status       string `json:"status"`
	Detail       string `json:"detail,omitempty"`
	ScriptPubkey *Bytes `json:"script_pubkey,omitempty"`
}

// BuildScriptPubkey returns the Script bytes of an approved filled template.
func BuildScriptPubkey(config TemplateConfig, length uint32) uint64 {
	if config.Template == "" || config.Script == nil {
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
	return templateResult{Status: "Built", ScriptPubkey: &lock}
}
