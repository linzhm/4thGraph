package main

import "github.com/linzhm/4thGraph/sdk/go/contractabi"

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
