package main

import (
	"bytes"
	"compress/gzip"
	"encoding/hex"
	"encoding/json"
	"io"
	"os"
	"strings"
	"testing"
)

func TestP23PublicRangeEncodings(t *testing.T) {
	b, err := os.ReadFile("testdata/range_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var rows []struct {
		Section  int
		Raw      string `json:"raw_hex"`
		Expected string `json:"uncompressed_hex"`
	}
	if err = json.Unmarshal(b, &rows); err != nil {
		t.Fatal(err)
	}
	if len(rows) != 5 {
		t.Fatal("five section vectors required")
	}
	for i, r := range rows {
		if r.Section != i+2 {
			t.Fatalf("wrong vector order")
		}
		raw, err := hex.DecodeString(r.Raw)
		if err != nil {
			t.Fatal(err)
		}
		out := make([]byte, len(raw))
		if err = canonicalPoint(out, raw, r.Section == 3 || r.Section == 6); err != nil {
			t.Fatal(err)
		}
		if hex.EncodeToString(out) != r.Expected {
			t.Errorf("section %d, different from ffjavascript 0.3.1", r.Section)
		}
	}
}

// snarkjs prints the computed file challenge before the historical transcript.
// Test the independently saved full logs as well as the field code.
func TestOfficialLogPins(t *testing.T) {
	for power, want := range map[string]string{"08": challenge08, "12": challenge12} {
		f, err := os.Open("testdata/snarkjs-verify-p" + power + ".log.gz")
		if err != nil {
			t.Fatal(err)
		}
		gz, err := gzip.NewReader(f)
		if err != nil {
			f.Close()
			t.Fatal(err)
		}
		raw, err := io.ReadAll(gz)
		gz.Close()
		f.Close()
		if err != nil {
			t.Fatal(err)
		}
		lines := strings.Split(string(raw), "\n")
		if len(lines) < 8 || !strings.Contains(lines[1], "Next challenge hash:") || !strings.Contains(lines[len(lines)-2], "Powers of Tau Ok!") {
			t.Fatalf("P%s snarkjs log incomplete", power)
		}
		digest := strings.Join(strings.Fields(strings.Join(lines[2:6], " ")), "")
		if digest != want || digest == challenge41 {
			t.Errorf("P%s independently computed %s", power, digest)
		}
	}
}

func TestInvalidMonomialEncoding(t *testing.T) {
	for _, width := range []int{96, 192} {
		raw := make([]byte, width)
		if canonicalPoint(make([]byte, width), raw, width == 192) == nil {
			t.Fatal("accepted infinity")
		}
		// The modulus itself is an alternative representation of field zero.
		copy(raw[width-48:], modulus[:])
		if err := canonicalPoint(make([]byte, width), raw, width == 192); err == nil || !strings.Contains(err.Error(), "noncanonical") {
			t.Errorf("accepted modulus in width %d", width)
		}
		raw[width-1] = 0x80
		if err := canonicalPoint(make([]byte, width), raw, width == 192); err == nil {
			t.Error("accepted bit flag in LEM field")
		}
	}
}

// Set CHALLENGE_P08 to the public Cardano prepared P08 file for the full-file
// positives and inert mutations. The base vector tests need no external file.
func TestTruncatedFile(t *testing.T) {
	path := os.Getenv("CHALLENGE_P08")
	if path == "" {
		t.Skip("set CHALLENGE_P08")
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	run := func(control bool) (result, error) { return bind(bytes.NewReader(raw), int64(len(raw)), control) }
	r, err := run(true)
	if err != nil || r.Computed != challenge08 || r.MonomialBytes != 147552 {
		t.Fatalf("truncated control: %+v, %v", r, err)
	}
	if _, err = run(false); err == nil {
		t.Fatal("accepted P08 as full P23")
	}
	s, _, err := layout(bytes.NewReader(raw), int64(len(raw)))
	if err != nil {
		t.Fatal(err)
	}
	for id := 2; id <= 6; id++ {
		// Substitute an already observed finite point of the same group in a
		// private in-memory copy. The resulting transcript must change.
		width, from := 96, s[2].offset
		if id == 3 || id == 6 {
			width, from = 192, s[3].offset
		}
		dst := raw[s[id].offset+s[id].size-int64(width) : s[id].offset+s[id].size]
		old := bytes.Clone(dst)
		copy(dst, raw[from:from+int64(width)])
		if _, err = run(true); err == nil || !strings.Contains(err.Error(), "challenge mismatch") {
			t.Errorf("section %d mutation: %v", id, err)
		}
		copy(dst, old)
	}
	raw[s[7].offset+4] ^= 1
	if _, err = run(true); err == nil || !strings.Contains(err.Error(), "contribution section") {
		t.Errorf("record mutation: %v", err)
	}
	raw[s[7].offset+4] ^= 1
	raw = raw[:len(raw)-1]
	if _, err = run(true); err == nil {
		t.Error("accepted truncated payload")
	}
}
