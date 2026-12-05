package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/frontend"
)

func decodeObject(object io.ReaderFrom, raw []byte) error {
	r := bytes.NewReader(raw)
	if _, err := object.ReadFrom(r); err != nil {
		return err
	}
	if r.Len() != 0 {
		return errors.New("unexpected data after the serialized object")
	}
	return nil
}

func verifyOuterCommand(args []string) error {
	flags := flag.NewFlagSet("verify-outer", flag.ContinueOnError)
	vkPath := flags.String("vk", "", "recipient-selected outer test verification key")
	pin := flags.String("vk-sha256", "", "independent SHA-256 pin for the outer key")
	if err := flags.Parse(args); err != nil {
		return err
	}
	if *vkPath == "" || *pin == "" || flags.NArg() != 2 {
		return errors.New("usage: recursive_probe verify-outer -vk outer.vk -vk-sha256 HEX spend.proof expected.signals.json")
	}
	keyBytes, err := readPinned(*vkPath, *pin)
	if err != nil {
		return err
	}
	vk := groth16.NewVerifyingKey(ecc.BLS12_381)
	if err := decodeObject(vk, keyBytes); err != nil {
		return fmt.Errorf("decode outer key: %w", err)
	}
	packet, err := os.ReadFile(flags.Arg(0))
	if err != nil {
		return err
	}
	proof := groth16.NewProof(ecc.BLS12_381)
	if err := decodeObject(proof, packet); err != nil {
		return fmt.Errorf("decode outer proof: %w", err)
	}
	signals, err := readSignals(flags.Arg(1))
	if err != nil {
		return err
	}
	pub, err := frontend.NewWitness(&circuit{Signals: signals}, ecc.BLS12_381.ScalarField(), frontend.PublicOnly())
	if err != nil {
		return err
	}
	if err := groth16.Verify(proof, vk, pub); err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(map[string]any{"scope": "outer-proof-of-demo70-spend-statement",
		"verified": true, "proof_bytes": len(packet), "outer_test_vk_sha256": *pin})
}
