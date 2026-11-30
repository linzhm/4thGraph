package main

import (
	"fmt"

	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/std/math/emulated"
)

const localWidth = 54

// Public fields use fixed little-endian 128-bit chunks of complete byte strings.
// The last five slots each carry two txid limbs, vout, satoshis, quantity,
// revision, kind, SEC1 prefix and the two limbs of the 32-byte SEC1 x bytes.
type LocalCircuit struct {
	PI              [localWidth]frontend.Variable `gnark:",public"`
	Raw             []frontend.Variable
	Parents         [][]frontend.Variable
	OwnerY, OutputY []emulated.Element[coord]
	stage           int
}

func localShape(name string) (*LocalCircuit, error) {
	stages := map[string]int{"mint": 1, "mint_a": 1, "mint_b": 1, "merge": 3, "next": 4, "roll": 4}
	i, ok := stages[name]
	if !ok {
		return nil, fmt.Errorf("invalid local stage %q", name)
	}
	c := &LocalCircuit{stage: i, Raw: make([]frontend.Variable, flatLengths[i]),
		OwnerY: make([]emulated.Element[coord], len(flatSources[i])), OutputY: make([]emulated.Element[coord], flatOutputCounts[i])}
	if i == 1 {
		c.Parents = [][]frontend.Variable{make([]frontend.Variable, flatLengths[0])}
	}
	return c, nil
}

func unpackTwo(api frontend.API, limbs []frontend.Variable) []frontend.Variable {
	var bytes []frontend.Variable
	for _, limb := range limbs {
		bits := api.ToBinary(limb, 128)
		for j := 0; j < 16; j++ {
			bytes = append(bytes, api.FromBinary(bits[8*j:8*j+8]...))
		}
	}
	return bytes
}
func selectBytes(api frontend.API, selector frontend.Variable, a, b []frontend.Variable) []frontend.Variable {
	out := make([]frontend.Variable, len(a))
	for i := range a {
		out[i] = api.Select(selector, b[i], a[i])
	}
	return out
}
func selectCoupon(api frontend.API, slot frontend.Variable, parent flatTx) flatOutput {
	a, b := parent.outputs[0], parent.outputs[1]
	return flatOutput{raw: selectBytes(api, slot, a.raw, b.raw), valueLE: a.valueLE, value: a.value,
		lockWithSize: selectBytes(api, slot, a.lockWithSize, b.lockWithSize), key: a.key,
		qty: api.Select(slot, b.qty, a.qty), revision: a.revision}
}

func integerBytes(api frontend.API, v frontend.Variable, n int) []frontend.Variable {
	bits := api.ToBinary(v, 8*n)
	out := make([]frontend.Variable, n)
	for i := range out {
		out[i] = api.FromBinary(bits[8*i : 8*i+8]...)
	}
	return out
}

// Reconstruct the exact selected TxOut from the public record authenticated by
// the parent proof (or by the ordinary receiver's verified proof DAG). The
// current signature's scriptCode and satoshi value take these same wire bytes.
func localInput(api frontend.API, pi, asset []frontend.Variable, fee bool) flatOutput {
	val := integerBytes(api, pi[3], 8)
	owner := append([]frontend.Variable{pi[7]}, unpackTwo(api, pi[8:10])...)
	api.AssertIsLessOrEqual(pi[3], maxSatoshis)
	if fee {
		key := wireConst(profileOwner("03fff97bd5755eeea420453a14355235d382f6472f8568a18b2f057a1460297556"))
		wireEqual(api, owner, key)
		api.AssertIsEqual(pi[3], 10000)
		lock := wireConcat(wireConst([]byte{35, 33}), key, wireConst([]byte{0xac}))
		return flatOutput{raw: wireConcat(val, lock), value: pi[3], valueLE: val, lockWithSize: lock, key: key}
	}
	rule := profileRule()
	code := wireConcat(wireConst([]byte{119, 0x4c, 81, '4', 'G', 'L', '1', 2}), wireConst(rule[:]), asset,
		integerBytes(api, pi[4], 8), integerBytes(api, pi[5], 4),
		wireConst([]byte{0x75, 33}), owner, wireConst([]byte{0xac}))
	return flatOutput{raw: wireConcat(val, code), value: pi[3], valueLE: val, lockWithSize: code, key: owner, qty: pi[4], revision: pi[5]}
}

func slotFields(api frontend.API, id []frontend.Variable, vout, kind frontend.Variable, out flatOutput) []frontend.Variable {
	q, rev := out.qty, out.revision
	if q == nil {
		q = 0
		rev = 0
	} // ordinary fee grammar carries no token values
	return []frontend.Variable{wireLE(api, id[:16]), wireLE(api, id[16:]), vout, out.value, q, rev,
		kind, out.key[0], wireLE(api, out.key[1:17]), wireLE(api, out.key[17:33])}
}

func (c *LocalCircuit) Define(api frontend.API) error {
	return c.withMarks(api, func(frontend.API, string) {})
}

// Size diagnostics can read the builder at the same transaction boundaries.
func (c *LocalCircuit) withMarks(api frontend.API, mark func(frontend.API, string)) error {
	stage := c.stage
	anchor := unpackTwo(api, c.PI[:2])
	expectedAsset := profileAsset()
	asset := wireConst(expectedAsset[:])
	wireEqual(api, unpackTwo(api, c.PI[2:4]), asset)
	var sources []flatPrev
	var ids [][]frontend.Variable
	used := make([]bool, 5)
	for vin, slot := range flatSources[stage] {
		fields := c.PI[4+10*vin : 4+10*(vin+1)]
		id := unpackTwo(api, fields[:2])
		var vout, kind frontend.Variable = slot.vout, 2
		prev := flatPrev{id: id}
		if stage == 1 {
			parent, err := constrainStage(api, 0, c.Parents[0], anchor, asset, nil, nil, mark)
			if err != nil {
				return err
			}
			wireEqual(api, id, parent.id)
			vout = c.Raw[37]
			api.AssertIsBoolean(vout)
			prev.dynamicVout = vout
			prev.output = selectCoupon(api, vout, parent)
			kind = 1
		} else {
			fee := slot.tx == 0
			if fee {
				kind = 0
				wireEqual(api, id, anchor)
			}
			if stage == 4 {
				vout = c.Raw[37]
				api.AssertIsBoolean(vout)
				prev.dynamicVout = vout
			}
			prev.output = localInput(api, fields, asset, fee)
		}
		ids = append(ids, id)
		sources = append(sources, prev)
		wireEqual(api, c.PI[4+10*vin:4+10*(vin+1)], slotFields(api, id, vout, kind, prev.output))
		used[vin] = true
	}
	mark(api, "local-input-descriptors")
	tx, err := constrainStage(api, stage, c.Raw, anchor, asset, sources, c.OwnerY, mark)
	if err != nil {
		return err
	}
	for j, out := range tx.outputs {
		if err := checkPubKey(api, out.key, &c.OutputY[j]); err != nil {
			return err
		}
		wireEqual(api, c.PI[34+10*j:34+10*(j+1)], slotFields(api, tx.id, j, 2, out))
		used[3+j] = true
	}
	for i, active := range used {
		if !active {
			for _, v := range c.PI[4+10*i : 4+10*(i+1)] {
				api.AssertIsEqual(v, 0)
			}
		}
	}
	ids = append(ids, tx.id)
	for i := range ids {
		for j := 0; j < i; j++ {
			a := api.IsZero(api.Sub(wireLE(api, ids[i][:16]), wireLE(api, ids[j][:16])))
			b := api.IsZero(api.Sub(wireLE(api, ids[i][16:]), wireLE(api, ids[j][16:])))
			api.AssertIsEqual(api.Mul(a, b), 0)
		}
	}
	mark(api, "local-output-owners-and-distinct-outpoints")
	return nil
}
