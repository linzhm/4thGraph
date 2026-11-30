package phase1bridge

import (
	"bytes"
	"fmt"
	"log"
	"os"
	"runtime/debug"
	"syscall"
	"time"

	"github.com/consensys/gnark/backend/groth16"
	phase "github.com/consensys/gnark/backend/groth16/bls12-381/mpcsetup"
	cs "github.com/consensys/gnark/constraint/bls12-381"
)

type StageTime struct {
	Wall float64 `json:"wall_s"`
	CPU  float64 `json:"process_cpu_s"`
}
type StageTimes map[string]StageTime
type clock struct {
	wall time.Time
	cpu  float64
}

func stamp() clock {
	var usage syscall.Rusage
	if err := syscall.Getrusage(syscall.RUSAGE_SELF, &usage); err != nil {
		panic(err)
	}
	return clock{time.Now(), float64(usage.Utime.Nano()+usage.Stime.Nano()) / 1e9}
}
func (t StageTimes) record(name string, start clock) {
	end := stamp()
	t[name] = StageTime{end.wall.Sub(start.wall).Seconds(), end.cpu - start.cpu}
	log.Printf("phase2 %s completed in %.3fs", name, t[name].Wall)
}

// LocalPhase2 executes the same Initialize / Verify / Seal sequence as gnark's
// VerifyPhase2. Separating calls records independent CPU and wall times. The
// participant state is serialized and read afresh before its verification.
func LocalPhase2(r1cs *cs.R1CS, commons *phase.SrsCommons) (groth16.ProvingKey, groth16.VerifyingKey, StageTimes, error) {
	t := StageTimes{}
	if len(commons.G1.AlphaTau) < r1cs.GetNbConstraints() {
		return nil, nil, t, fmt.Errorf("imported domain smaller than circuit")
	}
	start := stamp()
	participant := new(phase.Phase2)
	participant.Initialize(r1cs, commons)
	t.record("initialization", start)
	start = stamp()
	participant.Contribute()
	t.record("contribute", start)
	start = stamp()
	var serialized bytes.Buffer
	if _, err := participant.WriteTo(&serialized); err != nil {
		return nil, nil, t, err
	}
	next := new(phase.Phase2)
	if _, err := next.ReadFrom(&serialized); err != nil {
		return nil, nil, t, err
	}
	if serialized.Len() != 0 {
		return nil, nil, t, fmt.Errorf("trailing Phase 2 transcript bytes")
	}
	t.record("roundtrip", start)
	start = stamp()
	previous := new(phase.Phase2)
	evals := previous.Initialize(r1cs, commons)
	t.record("verification_initialization", start)
	start = stamp()
	if err := previous.Verify(next); err != nil {
		return nil, nil, t, err
	}
	t.record("verify_contribution", start)
	start = stamp()
	pk, vk := next.Seal(commons, &evals, []byte("4thGraph local Phase 2 bridge test v1"))
	t.record("seal", start)
	return pk, vk, t, nil
}

// SingleInitialization verifies a local contribution against the same
// deterministic initial state and keeps its evaluations. The initial transcript
// clone uses a temporary file so the complete encoding is never held in RAM.
func SingleInitialization(r *cs.R1CS, c *phase.SrsCommons) (groth16.ProvingKey, groth16.VerifyingKey, StageTimes, error) {
	return SingleInitializationThen(r, c, nil)
}

// SingleInitializationThen releases caller-owned Phase 1 tables once the
// stock initial state and the A/B/K evaluations have finished consuming them.
func SingleInitializationThen(r *cs.R1CS, c *phase.SrsCommons, afterInit func()) (groth16.ProvingKey, groth16.VerifyingKey, StageTimes, error) {
	t := StageTimes{}
	if len(c.G1.AlphaTau) < r.GetNbConstraints() {
		return nil, nil, t, fmt.Errorf("phase 1 domain smaller than circuit")
	}
	start := stamp()
	prev := new(phase.Phase2)
	log.Printf("phase2 initialization begins")
	evals := prev.Initialize(r, c)
	if afterInit != nil {
		afterInit()
	}
	t.record("initialization", start)
	debug.FreeOSMemory()
	log.Printf("phase2 initial state round trip begins")
	start = stamp()
	file, err := os.CreateTemp("", "bridge-initial-*.phase2")
	if err != nil {
		return nil, nil, t, err
	}
	defer os.Remove(file.Name())
	defer file.Close()
	if _, err = prev.WriteTo(file); err != nil {
		return nil, nil, t, err
	}
	if _, err = file.Seek(0, 0); err != nil {
		return nil, nil, t, err
	}
	next := new(phase.Phase2)
	if _, err = next.ReadFrom(file); err != nil {
		return nil, nil, t, err
	}
	t.record("roundtrip", start)
	start = stamp()
	log.Printf("phase2 contribution starts")
	next.Contribute()
	t.record("contribute", start)
	start = stamp()
	log.Printf("phase2 contribution verification starts")
	if err = prev.Verify(next); err != nil {
		return nil, nil, t, err
	}
	t.record("verify_contribution", start)
	start = stamp()
	prev = nil
	debug.FreeOSMemory()
	log.Printf("phase2 local seal starts")
	pk, vk := next.Seal(c, &evals, []byte("4thGraph local Phase 2 bridge test v1"))
	t.record("seal", start)
	return pk, vk, t, nil
}
