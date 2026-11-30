package main

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"math/big"
	"os"

	"github.com/consensys/gnark/frontend"
)

type localSlotClaim struct {
	TxID     string  `json:"txid"`
	Vout     *uint32 `json:"vout"`
	Satoshis *uint64 `json:"satoshis"`
	Amount   *uint64 `json:"amount"`
	Revision *uint32 `json:"revision"`
	Kind     *uint8  `json:"kind"`
	Owner    string  `json:"owner"`
}
type localClaim struct {
	Stage   string           `json:"stage"`
	Anchor  string           `json:"anchor"`
	Asset   string           `json:"asset"`
	Inputs  []localSlotClaim `json:"inputs"`
	Outputs []localSlotClaim `json:"outputs"`
}

func readLocalClaim(path string) (localClaim, error) {
	var c localClaim
	b, err := os.ReadFile(path)
	if err != nil {
		return c, err
	}
	d := json.NewDecoder(bytes.NewReader(b))
	d.DisallowUnknownFields()
	if err = d.Decode(&c); err != nil {
		return c, err
	}
	if d.Decode(new(any)) != io.EOF {
		return c, fmt.Errorf("trailing public claim")
	}
	return c, nil
}
func littleInt(b []byte) *big.Int {
	be := make([]byte, len(b))
	for i := range b {
		be[len(b)-i-1] = b[i]
	}
	return new(big.Int).SetBytes(be)
}
func pairOf(raw []byte, reverse bool) []frontend.Variable {
	b := append([]byte(nil), raw...)
	if reverse {
		for i, j := 0, len(b)-1; i < j; i, j = i+1, j-1 {
			b[i], b[j] = b[j], b[i]
		}
	}
	return []frontend.Variable{littleInt(b[:16]), littleInt(b[16:])}
}
func (p localClaim) fill(c *LocalCircuit) error {
	if p.Stage != map[int]string{1: "mint", 3: "merge", 4: "next"}[c.stage] {
		return fmt.Errorf("wrong local claim stage %q", p.Stage)
	}
	if len(p.Inputs) != len(flatSources[c.stage]) || len(p.Outputs) != flatOutputCounts[c.stage] {
		return fmt.Errorf("wrong number of input/output claims")
	}
	for i := range c.PI {
		c.PI[i] = 0
	}
	for i, s := range []string{p.Anchor, p.Asset} {
		b, e := hex.DecodeString(s)
		if e != nil || len(b) != 32 {
			return fmt.Errorf("invalid local context bytes")
		}
		copy(c.PI[2*i:2*i+2], pairOf(b, i == 0))
	}
	fill := func(slot localSlotClaim, offset int) error {
		tx, e := hex.DecodeString(slot.TxID)
		if e != nil || len(tx) != 32 {
			return fmt.Errorf("bad producer txid")
		}
		key, e := hex.DecodeString(slot.Owner)
		if e != nil || len(key) != 33 || (key[0] != 2 && key[0] != 3) {
			return fmt.Errorf("bad compressed owner")
		}
		if slot.Vout == nil || slot.Amount == nil || slot.Satoshis == nil || slot.Kind == nil || slot.Revision == nil {
			return fmt.Errorf("missing local slot field")
		}
		v := pairOf(tx, true)
		v = append(v, *slot.Vout, *slot.Satoshis, *slot.Amount, *slot.Revision, *slot.Kind, key[0])
		v = append(v, pairOf(key[1:], false)...)
		copy(c.PI[offset:offset+10], v)
		return nil
	}
	for i, slot := range p.Inputs {
		if err := fill(slot, 4+10*i); err != nil {
			return err
		}
	}
	for i, slot := range p.Outputs {
		if err := fill(slot, 34+10*i); err != nil {
			return err
		}
	}
	return nil
}
