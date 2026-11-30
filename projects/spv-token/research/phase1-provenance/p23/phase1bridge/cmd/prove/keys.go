//go:build preparedprobe

package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/backend/groth16"
)

type keyRecord struct{ Stage, R1CS, PtAU, PK, VK string }

func saveKeys(dir string, a inputs, pk groth16.ProvingKey, vk groth16.VerifyingKey) (keyRecord, error) {
	result := keyRecord{Stage: a.stage, R1CS: a.csPin, PtAU: a.ptauPin}
	parent := filepath.Dir(dir)
	if err := os.MkdirAll(parent, 0700); err != nil {
		return result, err
	}
	tmp, err := os.MkdirTemp(parent, ".keys-*")
	if err != nil {
		return result, err
	}
	defer os.RemoveAll(tmp)
	for _, key := range []struct {
		name string
		obj  io.WriterTo
		hash *string
	}{{"pk", pk, &result.PK}, {"vk", vk, &result.VK}} {
		f, err := os.Create(filepath.Join(tmp, key.name))
		if err != nil {
			return result, err
		}
		h := sha256.New()
		_, writeErr := key.obj.WriteTo(io.MultiWriter(f, h))
		closeErr := f.Close()
		if writeErr != nil {
			return result, writeErr
		}
		if closeErr != nil {
			return result, closeErr
		}
		*key.hash = fmt.Sprintf("%x", h.Sum(nil))
	}
	b, err := json.MarshalIndent(result, "", "  ")
	if err != nil {
		return result, err
	}
	if err = os.WriteFile(filepath.Join(tmp, "record.json"), append(b, '\n'), 0600); err != nil {
		return result, err
	}
	return result, os.Rename(tmp, dir)
}
func restoreKeys(a inputs) (groth16.ProvingKey, groth16.VerifyingKey, error) {
	b, err := os.ReadFile(filepath.Join(a.keys, "record.json"))
	if err != nil {
		return nil, nil, err
	}
	var record keyRecord
	if err = json.Unmarshal(b, &record); err != nil {
		return nil, nil, err
	}
	if record != (keyRecord{Stage: a.stage, R1CS: a.csPin, PtAU: a.ptauPin, PK: a.pkPin, VK: a.vkPin}) {
		return nil, nil, fmt.Errorf("saved keys differ from caller-approved stage, circuit, ptau or key digests")
	}
	pk, vk := groth16.NewProvingKey(ecc.BLS12_381), groth16.NewVerifyingKey(ecc.BLS12_381)
	if err = read(filepath.Join(a.keys, "pk"), a.pkPin, pk); err != nil {
		return nil, nil, err
	}
	if err = read(filepath.Join(a.keys, "vk"), a.vkPin, vk); err != nil {
		return nil, nil, err
	}
	return pk, vk, nil
}
