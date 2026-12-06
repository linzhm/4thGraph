package contractabi

import (
	"bytes"
	"encoding/json"
	"io"
	"unsafe"
)

const MaxPayload = 8 << 20

var input, output []byte

//go:wasmexport abi_buffer
func Buffer(length uint32) uint32 {
	if length == 0 || length > MaxPayload {
		return 0
	}
	input = make([]byte, length)
	return uint32(uintptr(unsafe.Pointer(unsafe.SliceData(input))))
}

// DecodeRequest reads one JSON request, rejecting unknown fields and trailing data.
func DecodeRequest(length uint32, request any) bool {
	if length == 0 || length != uint32(len(input)) {
		return false
	}
	reader := json.NewDecoder(bytes.NewReader(input))
	reader.DisallowUnknownFields()
	return reader.Decode(request) == nil && reader.Decode(&struct{}{}) == io.EOF
}

// EncodeResult packs the result pointer in the high word and byte length in the low word.
func EncodeResult(result any) uint64 {
	output, _ = json.Marshal(result)
	return uint64(uintptr(unsafe.Pointer(unsafe.SliceData(output))))<<32 | uint64(len(output))
}

type Project interface {
	Recognize(Request) Result
	Prepare(Request) Result
	BuildScriptSig(Request, *Prepared) Result
}

// Run dispatches a recognition or spend preparation request.
func Run(project Project, op string, length uint32) uint64 {
	if op != "recognize" && op != "prepare_spend" {
		return EncodeResult(Fail("InvalidRequest", "unknown project contract operation"))
	}
	return EncodeResult(run(project, op, length))
}

// BuildScriptSig binds the prepared data to a fresh recognition and preparation.
func BuildScriptSig(project Project, length uint32) uint64 {
	result := run(project, "build_script_sig", length)
	if result.Status != "Built" {
		return EncodeResult(Fail(result.Status, result.Detail))
	}
	if result.ScriptSig == nil {
		return EncodeResult(Fail("InvalidResult", "builder did not return ScriptSig bytes"))
	}
	return EncodeResult(Result{Status: "Built", ScriptSig: result.ScriptSig})
}

func run(project Project, op string, length uint32) Result {
	r := Request{Index: -1}
	result := Fail("InvalidRequest", "invalid JSON request")
	if DecodeRequest(length, &r) {
		if len(r.Prevout.Outpoint) != 36 || r.Prevout.Amount == nil || r.Prevout.Lock == nil {
			result = Fail("MissingContext", "actual prevout outpoint, amount, and lock are required")
		} else if op != "recognize" && (r.Index < 0 || len(r.Transaction.Inputs) == 0) {
			result = Fail("MissingContext", "spend requires a candidate and input index")
		} else {
			result = project.Recognize(r)
		}
		if op != "recognize" && result.Status == "Match" {
			result = project.Prepare(r)
			if op == "build_script_sig" && result.Status == "Prepared" {
				expected, _ := json.Marshal(result.Prepared)
				supplied, _ := json.Marshal(r.Prepared)
				if result.Prepared == nil || r.Prepared == nil || !bytes.Equal(expected, supplied) {
					result = Fail("CandidateMismatch", "prepared materials differ from the bound candidate")
				} else {
					result = project.BuildScriptSig(r, result.Prepared)
				}
			}
		}
	}
	return result
}

//go:wasmimport fourthgraph hash160
func hostHash160(data *byte, length uint32, out *byte)

func Hash160(data []byte) []byte {
	out := make([]byte, 20)
	hostHash160(unsafe.SliceData(data), uint32(len(data)), unsafe.SliceData(out))
	return out
}
