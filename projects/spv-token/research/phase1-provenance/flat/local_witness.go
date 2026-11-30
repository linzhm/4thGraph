package main

import (
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"

	"github.com/consensys/gnark/frontend"
)

// A mint opens the approval anchor. Transfers open only the current transaction.
// The caller supplies the independently selected public claim.
func loadLocal(packetPath, stageName string, claim localClaim) (*LocalCircuit, error) {
	shapeName := stageName
	if shapeName == "roll" {
		shapeName = "next"
	}
	c, err := localShape(shapeName)
	if err != nil {
		return nil, err
	}
	if err := claim.fill(c); err != nil {
		return nil, err
	}
	raw, err := os.ReadFile(packetPath)
	if err != nil {
		return nil, err
	}
	var packet flatRawPacket
	if err := json.Unmarshal(raw, &packet); err != nil {
		return nil, err
	}
	read := func(name string, dst []frontend.Variable) (witnessTx, error) {
		raw, err := hex.DecodeString(packet.Transactions[name])
		if err != nil {
			return witnessTx{}, err
		}
		if len(raw) != len(dst) {
			return witnessTx{}, fmt.Errorf("%s length %d differs from compiled %d", name, len(raw), len(dst))
		}
		for j, b := range raw {
			dst[j] = b
		}
		return decodeWitnessTx(raw)
	}
	tx, err := read(stageName, c.Raw)
	if err != nil {
		return nil, err
	}
	if len(tx.inputs) != len(c.OwnerY) || len(tx.outputs) != len(c.OutputY) {
		return nil, fmt.Errorf("wrong local input or output arity")
	}
	if c.stage == 1 {
		if len(c.Parents) != 1 {
			return nil, fmt.Errorf("mint requires one raw anchor")
		}
		parent, err := read("anchor", c.Parents[0])
		if err != nil {
			return nil, err
		}
		point := tx.inputs[0]
		if point.id != parent.id || uint64(point.index) >= uint64(len(parent.outputs)) {
			return nil, fmt.Errorf("mint references another anchor or vout")
		}
		c.OwnerY[0], err = witnessY(parent.outputs[point.index])
		if err != nil {
			return nil, err
		}
	} else {
		if len(c.Parents) != 0 {
			return nil, fmt.Errorf("transfer shape unexpectedly requires parent raw bytes")
		}
		for i, input := range claim.Inputs {
			key, err := hex.DecodeString(input.Owner)
			if err != nil {
				return nil, err
			}
			c.OwnerY[i], err = compressedY(key)
			if err != nil {
				return nil, err
			}
		}
	}
	for i, out := range tx.outputs {
		c.OutputY[i], err = witnessY(out)
		if err != nil {
			return nil, err
		}
	}
	return c, nil
}
