package main

//go:wasmexport recognize
func recognizeABI(length uint32) uint64 {
	return runLegacy(length, request{}, result{Status: "InvalidRequest"}, recognize)
}

//go:wasmexport construct_lock
func constructABI(length uint32) uint64 {
	return runLegacy(length, request{}, result{Status: "InvalidRequest"}, construct)
}

//go:wasmexport assemble_unlock
func assembleABI(length uint32) uint64 {
	return runLegacy(length, request{}, result{Status: "InvalidRequest"}, assemble)
}
