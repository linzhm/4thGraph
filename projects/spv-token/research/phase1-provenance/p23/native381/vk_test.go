package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"testing"

	bls "github.com/consensys/gnark-crypto/ecc/bls12-381"
	g381 "github.com/consensys/gnark/backend/groth16/bls12-381"
)

const p23VKFormat = "gnark-0.16.5-bls12-381-groth16-bsb22-affine-v1"

type p23VKRecord struct {
	Format    string             `json:"format"`
	BinarySHA string             `json:"canonical_compressed_vk_sha256"`
	Key       *g381.VerifyingKey `json:"public_parameters"`
}

func p23CheckReceiptABI(k *g381.VerifyingKey) error {
	if len(k.G1.K) != 3 || len(k.CommitmentKeys) != 1 || len(k.PublicAndCommitmentCommitted) != 1 || len(k.PublicAndCommitmentCommitted[0]) != 0 {
		return fmt.Errorf("expected one BLS381 public digest and one private BSB22 commitment")
	}
	return nil
}

func p23VKJSON(vk *g381.VerifyingKey, pin string) ([]byte, error) {
	rec := p23VKRecord{Format: p23VKFormat, BinarySHA: pin, Key: vk}
	out, err := json.MarshalIndent(rec, "", "  ")
	return append(out, '\n'), err
}

func p23CheckPoints(k *g381.VerifyingKey) error {
	g1 := []bls.G1Affine{k.G1.Alpha, k.G1.Beta, k.G1.Delta}
	g1 = append(g1, k.G1.K...)
	for _, p := range g1 {
		if !p.IsOnCurve() || !p.IsInSubGroup() {
			return fmt.Errorf("invalid BLS12-381 G1 affine coordinates")
		}
	}
	g2 := []bls.G2Affine{k.G2.Beta, k.G2.Gamma, k.G2.Delta}
	for _, c := range k.CommitmentKeys {
		g2 = append(g2, c.G, c.GSigmaNeg)
	}
	for _, p := range g2 {
		if !p.IsOnCurve() || !p.IsInSubGroup() {
			return fmt.Errorf("invalid BLS12-381 G2 affine coordinates")
		}
	}
	return nil
}

// Map-key order and insignificant whitespace can change without changing the
// public parameters. Preserve exact scalar representations; duplicate object
// keys would add tokens beyond the unique canonical representation.
func p23JSONShape(b []byte) ([]byte, int, error) {
	var value any
	d := json.NewDecoder(bytes.NewReader(b))
	d.UseNumber()
	if err := d.Decode(&value); err != nil {
		return nil, 0, err
	}
	stable, err := json.Marshal(value)
	if err != nil {
		return nil, 0, err
	}
	tokens := 0
	d = json.NewDecoder(bytes.NewReader(b))
	d.UseNumber()
	for {
		_, err := d.Token()
		if err == io.EOF {
			break
		}
		if err != nil {
			return nil, 0, err
		}
		tokens++
	}
	return stable, tokens, nil
}

func readP23VK(path, pin string) (*g381.VerifyingKey, []byte, error) {
	if len(pin) != 64 {
		return nil, nil, fmt.Errorf("independent native VK SHA-256 required")
	}
	b, err := os.ReadFile(path)
	if err != nil {
		return nil, nil, err
	}
	if t := bytes.TrimSpace(b); len(t) > 0 && t[0] == '{' {
		var rec p23VKRecord
		d := json.NewDecoder(bytes.NewReader(t))
		d.DisallowUnknownFields()
		if err = d.Decode(&rec); err != nil {
			return nil, nil, err
		}
		if d.Decode(new(any)) != io.EOF || rec.Key == nil || rec.Format != p23VKFormat || rec.BinarySHA != pin {
			return nil, nil, fmt.Errorf("invalid VK coordinate record or pin")
		}
		// Reject noncanonical field spellings and coordinates silently reduced
		// modulo p. In particular, the stored y must be the actual curve y,
		// not just an arbitrary value with the same compressed sign.
		canonical, err := p23VKJSON(rec.Key, pin)
		if err != nil {
			return nil, nil, err
		}
		x, n, err := p23JSONShape(t)
		if err != nil {
			return nil, nil, err
		}
		y, m, err := p23JSONShape(canonical)
		if err != nil {
			return nil, nil, err
		}
		if n != m || !bytes.Equal(x, y) {
			return nil, nil, fmt.Errorf("ambiguous or noncanonical VK coordinate record")
		}
		if err = p23CheckPoints(rec.Key); err != nil {
			return nil, nil, err
		}
		b, err = bytesOf(rec.Key)
		if err != nil {
			return nil, nil, err
		}
	}
	if checksum(b) != pin {
		return nil, nil, fmt.Errorf("approved VK fingerprint mismatch")
	}
	var vk g381.VerifyingKey
	n, err := vk.ReadFrom(bytes.NewReader(b))
	if err != nil {
		return nil, nil, err
	}
	if n != int64(len(b)) {
		return nil, nil, fmt.Errorf("trailing bytes in VK")
	}
	canonical, err := bytesOf(&vk)
	if err != nil {
		return nil, nil, err
	}
	if !bytes.Equal(canonical, b) {
		return nil, nil, fmt.Errorf("expected canonical compressed VK encoding")
	}
	return &vk, b, nil
}

func TestP23VKCodec(t *testing.T) {
	path := os.Getenv("P23_VK_SOURCE")
	if path == "" {
		t.Skip("use run.py vk-json")
	}
	pin := os.Getenv("P23_MERGE_PIN")
	vk, b, err := readP23VK(path, pin)
	if err != nil {
		t.Fatal(err)
	}
	if os.Getenv("P23_VK_RESTORE") != "1" {
		b, err = p23VKJSON(vk, pin)
		if err != nil {
			t.Fatal(err)
		}
	}
	if err = os.WriteFile(os.Getenv("P23_VK_DEST"), b, 0600); err != nil {
		t.Fatal(err)
	}
}
