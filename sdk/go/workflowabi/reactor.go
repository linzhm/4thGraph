//go:build wasip1

package workflowabi

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"reflect"
	"strings"
	"unsafe"
)

const MaxPayload = 8 << 20

var input, output []byte

// Reject ambiguous JSON before decoding into structs. Different consumers
// may otherwise display one duplicate value and sign another one.
func readValue(d *json.Decoder, depth int) error {
	if depth > 128 {
		return fmt.Errorf("JSON nesting exceeds limit")
	}
	t, err := d.Token()
	if err != nil {
		return err
	}
	delim, composite := t.(json.Delim)
	if !composite {
		return nil
	}
	switch delim {
	case '{':
		seen := map[string]bool{}
		for d.More() {
			key, err := d.Token()
			if err != nil {
				return err
			}
			name, ok := key.(string)
			if !ok || seen[name] {
				return fmt.Errorf("duplicate or invalid JSON key")
			}
			seen[name] = true
			if err := readValue(d, depth+1); err != nil {
				return err
			}
		}
		end, err := d.Token()
		if err != nil || end != json.Delim('}') {
			return fmt.Errorf("invalid JSON object")
		}
	case '[':
		for d.More() {
			if err := readValue(d, depth+1); err != nil {
				return err
			}
		}
		end, err := d.Token()
		if err != nil || end != json.Delim(']') {
			return fmt.Errorf("invalid JSON array")
		}
	default:
		return fmt.Errorf("unexpected JSON delimiter")
	}
	return nil
}
func unambiguous(raw []byte) bool {
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	if readValue(d, 0) != nil {
		return false
	}
	_, err := d.Token()
	return err == io.EOF
}

// Go's decoder accepts case-insensitive field aliases and missing scalar
// fields. Require exact ABI names and explicit non-null required fields,
// including every field of each serialized parent transaction.
func strictShape(raw json.RawMessage, typ reflect.Type) bool {
	if bytes.Equal(bytes.TrimSpace(raw), []byte("null")) {
		return false
	}
	if typ.Kind() == reflect.Pointer {
		return strictShape(raw, typ.Elem())
	}
	if typ == reflect.TypeOf(Bytes{}) {
		return true
	} // decoder requires a hex string
	switch typ.Kind() {
	case reflect.Struct:
		var obj map[string]json.RawMessage
		if json.Unmarshal(raw, &obj) != nil || obj == nil {
			return false
		}
		known := map[string]bool{}
		for i := 0; i < typ.NumField(); i++ {
			field := typ.Field(i)
			parts := strings.Split(field.Tag.Get("json"), ",")
			name := parts[0]
			if name == "" || name == "-" {
				continue
			}
			known[name] = true
			val, exists := obj[name]
			optional := len(parts) > 1 && parts[1] == "omitempty"
			if !exists {
				if optional {
					continue
				}
				return false
			}
			if !strictShape(val, field.Type) {
				return false
			}
		}
		for name := range obj {
			if !known[name] {
				return false
			}
		}
	case reflect.Slice:
		var arr []json.RawMessage
		if json.Unmarshal(raw, &arr) != nil || arr == nil {
			return false
		}
		for _, val := range arr {
			if !strictShape(val, typ.Elem()) {
				return false
			}
		}
	}
	return true
}

func Buffer(length uint32) uint32 {
	if length == 0 || length > MaxPayload {
		return 0
	}
	input = make([]byte, length)
	return uint32(uintptr(unsafe.Pointer(unsafe.SliceData(input))))
}
func Run(op string, length uint32) uint64 {
	var result any = fail("invalid JSON request")
	if length == uint32(len(input)) && length > 0 && unambiguous(input) {
		if op == "describe" && strictShape(input, reflect.TypeOf(struct{}{})) {
			var req struct{}
			dec := json.NewDecoder(bytes.NewReader(input))
			dec.DisallowUnknownFields()
			if dec.Decode(&req) == nil && dec.Decode(&struct{}{}) == io.EOF {
				result = Describe()
			}
		} else if op != "describe" {
			var header map[string]json.RawMessage
			var profile string
			_ = json.Unmarshal(input, &header)
			_ = json.Unmarshal(header["profile"], &profile)
			if profile == CounterProfile && strictShape(input, reflect.TypeOf(CounterRequest{})) {
				var req CounterRequest
				dec := json.NewDecoder(bytes.NewReader(input))
				dec.DisallowUnknownFields()
				if dec.Decode(&req) == nil && dec.Decode(&struct{}{}) == io.EOF {
					switch op {
					case "prepare":
						result = PrepareCounter(req)
					case "complete":
						result = CompleteCounter(req)
					default:
						result = fail("unknown operation")
					}
				}
			} else if strictShape(input, reflect.TypeOf(Request{})) {
				var req Request
				dec := json.NewDecoder(bytes.NewReader(input))
				dec.DisallowUnknownFields()
				if dec.Decode(&req) == nil && dec.Decode(&struct{}{}) == io.EOF {
					switch op {
					case "prepare":
						result = Prepare(req)
					case "complete":
						result = Complete(req)
					default:
						result = fail("unknown operation")
					}
				}
			}
		}
	}
	output, _ = json.Marshal(result)
	return uint64(uintptr(unsafe.Pointer(unsafe.SliceData(output))))<<32 | uint64(len(output))
}
