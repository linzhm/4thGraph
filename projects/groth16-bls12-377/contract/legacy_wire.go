package main

import "github.com/linzhm/4thGraph/sdk/go/contractabi"

// Used only to rebuild the historical project-specific reactors.
func runLegacy[Request, Result any](length uint32, request Request, invalid Result, handle func(Request) Result) uint64 {
	if !contractabi.DecodeRequest(length, &request) {
		return contractabi.EncodeResult(invalid)
	}
	return contractabi.EncodeResult(handle(request))
}
