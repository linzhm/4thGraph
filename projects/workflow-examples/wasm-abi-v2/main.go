//go:build wasip1

// Hand-written example profile; not compiler-generated or a MOSAIC adapter.
package main

import abi "github.com/linzhm/4thGraph/sdk/go/workflowabi"

//go:wasmexport abi_buffer
func buffer(n uint32) uint32 { return abi.Buffer(n) }

//go:wasmexport describe
func describe(n uint32) uint64 { return abi.Run("describe", n) }

//go:wasmexport prepare
func prepare(n uint32) uint64 { return abi.Run("prepare", n) }

//go:wasmexport complete
func complete(n uint32) uint64 { return abi.Run("complete", n) }
func main()                    {}
