package main

import (
	"os"
	"path/filepath"
	"runtime"
	"runtime/debug"
	"testing"
	"unsafe"

	"github.com/consensys/gnark-crypto/ecc"
	native "github.com/consensys/gnark/backend/groth16"
	cs381 "github.com/consensys/gnark/constraint/bls12-381"
)

func TestP23Layout(t *testing.T) {
	path := os.Getenv("P23_R1CS")
	if path == "" {
		t.Skip("use run.py layout")
	}
	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	cs := native.NewCS(ecc.BLS12_381).(*cs381.R1CS)
	n, err := cs.ReadFrom(f)
	if err != nil {
		t.Fatal(err)
	}
	st, err := f.Stat()
	if err != nil || st.Size() != n {
		t.Fatal("invalid R1CS length", err)
	}
	debug.FreeOSMemory()
	var mem runtime.MemStats
	runtime.ReadMemStats(&mem)
	levels := 0
	for _, l := range cs.Levels {
		levels += len(l)
	}
	report := map[string]any{"source": "decoded gnark BLS381 R1CS, post-GC", "r1cs_bytes": n, "rows": cs.GetNbConstraints(), "heap_alloc_bytes": mem.HeapAlloc, "call_data_len": len(cs.CallData), "call_data_cap": cap(cs.CallData), "call_word_bytes": unsafe.Sizeof(cs.CallData[0]), "instruction_len": len(cs.Instructions), "instruction_cap": cap(cs.Instructions), "packed_instruction_bytes": unsafe.Sizeof(cs.Instructions[0]), "level_count": len(cs.Levels), "level_entry_count": levels, "coefficient_count": len(cs.Coefficients), "coefficient_bytes": unsafe.Sizeof(cs.Coefficients[0])}
	if err = writeJSON(filepath.Join(os.Getenv("P23_OUT"), "decoded-layout.json"), report); err != nil {
		t.Fatal(err)
	}
	runtime.KeepAlive(cs)
}
