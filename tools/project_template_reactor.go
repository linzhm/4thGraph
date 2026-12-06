// Project ABI reactor for packages that publish only a fixed-slot locking template.
package main

import (
	"bytes"
	_ "embed"
	"encoding/json"

	abi "github.com/linzhm/4thGraph/sdk/go/contractabi"
)

//go:embed lock-template.json
var compiledTemplate []byte

type project struct{}

func (project) Recognize(r abi.Request) abi.Result {
	var config abi.TemplateConfig
	if json.Unmarshal(compiledTemplate, &config) != nil || config.Template == "" || len(config.Script) == 0 {
		return abi.Fail("InvalidTemplate", "missing generated template configuration")
	}
	lock := r.Prevout.Lock
	if len(lock) != len(config.Script) {
		return abi.Result{Status: "NoMatch"}
	}
	previous := 0
	var parameters abi.Bytes
	for _, slot := range config.Slots {
		if slot.Offset < previous || slot.Length <= 0 || slot.Offset > len(lock)-slot.Length {
			return abi.Fail("InvalidTemplate", "invalid generated slot")
		}
		if !bytes.Equal(config.Script[previous:slot.Offset], lock[previous:slot.Offset]) {
			return abi.Result{Status: "NoMatch"}
		}
		previous = slot.Offset + slot.Length
		parameters = append(parameters, lock[slot.Offset:previous]...)
	}
	if !bytes.Equal(config.Script[previous:], lock[previous:]) {
		return abi.Result{Status: "NoMatch"}
	}
	return abi.Result{Status: "Match", Parameters: parameters}
}

func (project) Prepare(abi.Request) abi.Result {
	return abi.Fail("UnsupportedPath", "template package has no spend paths")
}

func (project) Assemble(abi.Request, *abi.Prepared) abi.Result {
	return abi.Fail("UnsupportedPath", "template package has no spend paths")
}

//go:wasmexport recognize
func recognize(n uint32) uint64 { return abi.Run(project{}, "recognize", n) }

//go:wasmexport prepare_spend
func prepare(n uint32) uint64 { return abi.Run(project{}, "prepare_spend", n) }

//go:wasmexport assemble_unlock
func assemble(n uint32) uint64 { return abi.Run(project{}, "assemble_unlock", n) }

//go:wasmexport build_lock
func buildLock(n uint32) uint64 { return abi.BuildLock(compiledTemplate, n) }

func main() {}
