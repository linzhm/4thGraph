package main

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"

	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/std/math/emulated"
)

const maxSatoshis = 2100000000000000

// A fixed-layout parser whose pinned fields remain constrained to the original
// private raw bytes. Substituting their checked values also lets SHA fold public
// profile constants. Variable bytes are explicitly range-checked.
type wireReader struct {
	api frontend.API
	raw []frontend.Variable
	at  int
}

func (r *wireReader) take(n int) []frontend.Variable {
	start := r.at
	r.at += n
	return r.raw[start:r.at]
}
func (r *wireReader) bytes(n int) []frontend.Variable {
	b := r.take(n)
	for _, x := range b {
		r.api.ToBinary(x, 8)
	}
	return b
}
func (r *wireReader) bind(expected []frontend.Variable) []frontend.Variable {
	actual := r.take(len(expected))
	for i := range actual {
		r.api.AssertIsEqual(actual[i], expected[i])
		actual[i] = expected[i]
	}
	return actual
}
func wireConst(b []byte) []frontend.Variable {
	v := make([]frontend.Variable, len(b))
	for i := range b {
		v[i] = int(b[i])
	}
	return v
}
func (r *wireReader) literal(b ...byte) []frontend.Variable { return r.bind(wireConst(b)) }
func wireConcat(parts ...[]frontend.Variable) []frontend.Variable {
	var all []frontend.Variable
	for _, p := range parts {
		all = append(all, p...)
	}
	return all
}
func wireLE(api frontend.API, b []frontend.Variable) frontend.Variable {
	var n frontend.Variable = 0
	for i := len(b) - 1; i >= 0; i-- {
		n = api.Add(api.Mul(n, 256), b[i])
	}
	return n
}
func wireEqual(api frontend.API, a, b []frontend.Variable) {
	for i := range a {
		api.AssertIsEqual(a[i], b[i])
	}
}

type flatOutput struct {
	raw, valueLE, lockWithSize, key []frontend.Variable
	value, qty, revision            frontend.Variable
}

type flatInput struct {
	prev                           *flatOutput
	outpoint, sequence, sigR, sigS []frontend.Variable
}

type flatTx struct {
	id      []frontend.Variable
	outputs []flatOutput
}

type sourceSlot struct{ tx, vout int }

func profileAsset() [32]byte { return sha256.Sum256([]byte("4thGraph/provenance-lab/test-asset/v1")) }
func profileRule() [32]byte  { return sha256.Sum256([]byte("4thGraph/provenance-lab/rules/v1")) }

func profileOwner(s string) []byte {
	b, err := hex.DecodeString(s)
	if err != nil {
		panic(err)
	}
	return b
}

func readOutput(r *wireReader, asset []frontend.Variable, isAnchor bool, vout int) flatOutput {
	start := r.at
	var out flatOutput
	lockLen := r.at + 8
	if isAnchor {
		out.valueLE = r.literal(0x10, 0x27, 0, 0, 0, 0, 0, 0) // exactly 10,000 sat
	} else {
		out.valueLE = r.bytes(8)
	}
	out.value = wireLE(r.api, out.valueLE)
	r.api.AssertIsLessOrEqual(out.value, maxSatoshis)
	isFee := isAnchor && vout == 2
	if isFee {
		r.literal(35)
	} else {
		kind := byte(2) // token
		if isAnchor {
			kind = 1
		} // coupon
		r.literal(119, 0x4c, 81, '4', 'G', 'L', '1', kind)
		rule := profileRule()
		r.literal(rule[:]...)
		r.bind(asset)
		if isAnchor {
			cap := []byte{30, 40}[vout]
			out.qty = wireLE(r.api, r.literal(cap, 0, 0, 0, 0, 0, 0, 0))
			out.revision = wireLE(r.api, r.literal(0, 0, 0, 0))
		} else {
			out.qty = wireLE(r.api, r.bytes(8))
			out.revision = wireLE(r.api, r.bytes(4))
		}
		r.literal(0x75) // OP_DROP
	}
	r.literal(33)
	if isAnchor {
		key := "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"
		if isFee {
			key = "03fff97bd5755eeea420453a14355235d382f6472f8568a18b2f057a1460297556"
		}
		out.key = r.literal(profileOwner(key)...)
	} else {
		out.key = r.bytes(33)
	}
	r.literal(0xac) // OP_CHECKSIG
	out.raw = r.raw[start:r.at]
	out.lockWithSize = r.raw[lockLen:r.at]
	return out
}

func readForkIDSignature(r *wireReader) (sigR, sigS []frontend.Variable) {
	// One 73-byte script containing a 72-byte direct push. Positive R
	// requires the single leading zero. The 32-byte S integer uses minimal DER.
	r.literal(73, 72, 0x30, 0x45, 0x02, 0x21, 0x00)
	sigR = r.bytes(32)
	r.api.AssertIsEqual(r.api.ToBinary(sigR[0], 8)[7], 1)
	r.literal(0x02, 0x20)
	sigS = r.bytes(32)
	r.api.AssertIsEqual(r.api.ToBinary(sigS[0], 8)[7], 0)
	secondHigh := r.api.ToBinary(sigS[1], 8)[7]
	r.api.AssertIsEqual(r.api.Mul(r.api.IsZero(sigS[0]), r.api.Sub(1, secondHigh)), 0)
	r.literal(0x41) // SIGHASH_ALL | FORKID
	return
}

var flatSources = [][]sourceSlot{nil, {{0, 0}}, {{0, 1}}, {{1, 0}, {2, 0}, {0, 2}}, {{3, 1}}, {{4, 0}}}
var flatLengths = []int{373, 252, 252, 608, 380, 380}
var flatOutputCounts = []int{3, 1, 1, 2, 2, 2}

type flatPrev struct {
	dynamicVout frontend.Variable // optional one-byte index, constrained to 0/1 by the mint caller
	id          []frontend.Variable
	output      flatOutput
}

// constrainStage verifies one transition using authenticated input TxOuts.
// The enclosing relation binds each parent's id and complete selected output:
// the full-history caller gets both from a previously checked transaction.
func constrainStage(api frontend.API, i int, raw, approvedAnchor, asset []frontend.Variable,
	parents []flatPrev, ys []emulated.Element[emulated.Secp256k1Fp],
	mark func(frontend.API, string)) (flatTx, error) {
	var tx flatTx
	if i < 0 || i >= len(flatSources) || len(parents) != len(flatSources[i]) || len(ys) != len(parents) {
		return tx, fmt.Errorf("invalid transition or parent shape")
	}
	if len(raw) != flatLengths[i] {
		return tx, fmt.Errorf("wrong raw length for stage %d", i)
	}
	r := wireReader{api: api, raw: append([]frontend.Variable(nil), raw...)}
	version := r.literal(2, 0, 0, 0)
	inputs := make([]flatInput, len(flatSources[i]))
	if i == 0 {
		// Pre-anchor funding is an external approval boundary. Allow any
		// 36-byte source and 22-byte unlocking script of this fixed shape.
		r.literal(1)
		r.bytes(36)
		r.literal(22)
		r.bytes(22)
		r.literal(255, 255, 255, 255)
	} else {
		r.literal(byte(len(inputs)))
	}
	for vin, slot := range flatSources[i] {
		from := parents[vin]
		start := r.at
		txid := r.bind(from.id)
		var index []frontend.Variable
		if from.dynamicVout == nil {
			index = r.literal(byte(slot.vout), 0, 0, 0)
		} else {
			index = r.bind([]frontend.Variable{from.dynamicVout, 0, 0, 0})
		}
		if i == 1 || i == 2 {
			if err := checkCoupon(api, txid, wireLE(api, index), approvedAnchor); err != nil {
				return tx, err
			}
		}
		inputs[vin].outpoint = r.raw[start:r.at]
		inputs[vin].prev = &from.output
		inputs[vin].sigR, inputs[vin].sigS = readForkIDSignature(&r)
		inputs[vin].sequence = r.literal(255, 255, 255, 255)
	}
	r.literal(byte(flatOutputCounts[i]))
	var outputsBytes []frontend.Variable
	var satOut frontend.Variable = 0
	for j := 0; j < flatOutputCounts[i]; j++ {
		out := readOutput(&r, asset, i == 0, j)
		tx.outputs = append(tx.outputs, out)
		outputsBytes = append(outputsBytes, out.raw...)
		satOut = api.Add(satOut, out.value)
	}
	api.AssertIsLessOrEqual(satOut, maxSatoshis)
	locktime := r.literal(0, 0, 0, 0)
	if r.at != len(r.raw) {
		return tx, fmt.Errorf("trailing bytes in stage %d", i)
	}
	tx.id = digest256(api, r.raw)
	mark(api, fmt.Sprintf("tx%d-txid-and-wire", i))
	if i == 0 {
		wireEqual(api, approvedAnchor, tx.id)
		return tx, nil
	}
	var prevouts, sequences []frontend.Variable
	var satIn frontend.Variable = 0
	for _, input := range inputs {
		prevouts = append(prevouts, input.outpoint...)
		sequences = append(sequences, input.sequence...)
		satIn = api.Add(satIn, input.prev.value)
	}
	api.AssertIsLessOrEqual(satOut, satIn)
	prevoutsHash := digest256(api, prevouts)
	sequencesHash := digest256(api, sequences)
	outputsHash := digest256(api, outputsBytes)
	mark(api, fmt.Sprintf("tx%d-ForkID-shared", i))
	for vin, input := range inputs {
		preimage := wireConcat(version, prevoutsHash, sequencesHash, input.outpoint,
			input.prev.lockWithSize, input.prev.valueLE, input.sequence, outputsHash,
			locktime, wireConst([]byte{0x41, 0, 0, 0}))
		digest := digest256(api, preimage)
		mark(api, fmt.Sprintf("tx%d-vin%d-ForkID-final", i, vin))
		if err := checkOwner(api, digest, input.prev.key, input.sigR, input.sigS, &ys[vin]); err != nil {
			return tx, err
		}
		mark(api, fmt.Sprintf("tx%d-vin%d-owner", i, vin))
	}
	x := tx.outputs
	switch i {
	case 1, 2:
		if err := checkMint(api, inputs[0].prev.qty, x[0].qty, x[0].revision); err != nil {
			return tx, err
		}
	case 3:
		a, b := inputs[0].prev, inputs[1].prev
		if err := checkTransferTwo(api, a.qty, b.qty, x[0].qty, x[1].qty, a.revision, b.revision, x[0].revision, x[1].revision); err != nil {
			return tx, err
		}
	case 4, 5:
		a := inputs[0].prev
		if err := checkTransferOne(api, a.qty, x[0].qty, x[1].qty, a.revision, x[0].revision, x[1].revision); err != nil {
			return tx, err
		}
	}
	mark(api, fmt.Sprintf("tx%d-forth", i))
	return tx, nil
}

func constrainTransactions(api frontend.API, c *FlatCircuit) error {
	n := len(c.Raw)
	if n < 4 || n > 6 {
		return fmt.Errorf("expected four to six transactions, got %d", n)
	}
	if len(c.OwnerY) != n+1 || len(c.OutputY) != n-2 {
		return fmt.Errorf("wrong EC witness shape for %d transactions", n)
	}
	assetBytes := profileAsset()
	asset := wireConst(assetBytes[:])
	wireEqual(api, c.Asset[:], asset)
	txs := make([]flatTx, n)
	signatureIndex := 0
	var last flatTx
	for i := range txs {
		parents := make([]flatPrev, len(flatSources[i]))
		for vin, slot := range flatSources[i] {
			from := &txs[slot.tx]
			parents[vin] = flatPrev{id: from.id, output: from.outputs[slot.vout]}
		}
		end := signatureIndex + len(parents)
		var err error
		txs[i], err = constrainStage(api, i, c.Raw[i], c.Anchor[:], asset, parents, c.OwnerY[signatureIndex:end], c.mark)
		if err != nil {
			return err
		}
		signatureIndex = end
		last = txs[i]
	}
	// All output slots other than those below are spent in this DAG and their
	// compressed keys have been validated by the corresponding owner checks.
	unspent := []flatOutput{txs[3].outputs[0], txs[3].outputs[1]}
	switch n {
	case 5:
		unspent = []flatOutput{txs[3].outputs[0], txs[4].outputs[0], txs[4].outputs[1]}
	case 6:
		unspent = []flatOutput{txs[3].outputs[0], txs[4].outputs[1], txs[5].outputs[0], txs[5].outputs[1]}
	}
	for i, out := range unspent {
		if err := checkPubKey(api, out.key, &c.OutputY[i]); err != nil {
			return err
		}
	}

	// Distinct producer transactions make every consumed outpoint unique:
	// the shared anchor's three uses have statically distinct vouts.
	for i := range txs {
		for j := 0; j < i; j++ {
			var same frontend.Variable = 1
			for _, k := range []int{0, 16} {
				a, b := wireLE(api, txs[i].id[k:k+16]), wireLE(api, txs[j].id[k:k+16])
				same = api.Mul(same, api.IsZero(api.Sub(a, b)))
			}
			api.AssertIsEqual(same, 0)
		}
	}

	wireEqual(api, c.TargetTxID[:], last.id)
	api.AssertIsBoolean(c.TargetVout)
	a, b := last.outputs[0], last.outputs[1]
	selectOut := func(first, second frontend.Variable) frontend.Variable {
		return api.Select(c.TargetVout, second, first)
	}
	api.AssertIsEqual(c.Amount, selectOut(a.qty, b.qty))
	api.AssertIsEqual(c.Revision, selectOut(a.revision, b.revision))
	api.AssertIsEqual(c.Satoshis, selectOut(a.value, b.value))
	for i := range c.Owner {
		api.AssertIsEqual(c.Owner[i], selectOut(a.key[i], b.key[i]))
	}
	c.mark(api, "target-and-distinct-outpoints")
	return nil
}
