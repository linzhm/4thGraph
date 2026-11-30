// Command challenge recomputes the Cardano ceremony monomial transcript hash.
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"math/bits"
	"os"
	"slices"
	"time"

	"github.com/consensys/gnark-crypto/ecc/bls12-381/fp"
	"golang.org/x/crypto/blake2b"
)

const (
	response41       = "e549a60b0491eccee515753441254c9f0842f8449cda14f04525b0ae5f31bc492e68e0c735c282768ca7f9f97259f144a59de993d128353e7ca8ddfcceb6dcef"
	challenge41      = "5b77b8a8f1d5bf729a169ba6cfcbed9d5dc9e1e9a79748f07a9950a242f3fa1fbb6236f755328c9b708eed517a710b43c89c0de0d0ccaab261f4409d265390e9"
	contributionsSHA = "b4068ec9630df62f5426e50041968ac56f1878e1a4853c82ef1e837a32e52a67"
	challenge08      = "9632af88b16193cf19702c7cccd95e80561ec5492c0435470db84bf6825fe74006ce8fbb4ffb16fea9754cda7fcf4928072c689a7970ed2dde71f1dd8913b052"
	challenge12      = "64152a4f03e69b17805dbe48d7227d4c5cb26ca87d419f0ae1a948669af75e5b6b63446f2aa8c27aca15ef40c9fec514d042bc2341417906c66f1e64662e8baf"
)

var le = binary.LittleEndian
var modulus = func() [48]byte {
	var q [48]byte
	fp.Modulus().FillBytes(q[:])
	slices.Reverse(q[:])
	return q
}()

type section struct{ offset, size int64 }
type result struct {
	Power         uint32  `json:"file_power"`
	Scope         string  `json:"comparison_scope"`
	MonomialBytes int64   `json:"monomial_bytes"`
	Response      string  `json:"response_hash"`
	Computed      string  `json:"computed_challenge"`
	Expected      string  `json:"expected_challenge"`
	Elapsed       float64 `json:"elapsed_seconds"`
}

func layout(f io.ReaderAt, size int64) (sections [16]section, power uint32, err error) {
	var header [12]byte
	if _, err = f.ReadAt(header[:], 0); err != nil {
		return
	}
	ids := []int{1, 2, 3, 4, 5, 6, 7, 12, 13, 14, 15}
	if string(header[:4]) != "ptau" || le.Uint32(header[4:]) != 1 || le.Uint32(header[8:]) != uint32(len(ids)) {
		return sections, 0, errors.New("expected a prepared snarkjs v1 file with 11 sections")
	}
	pos := int64(12)
	for _, id := range ids {
		if _, err = f.ReadAt(header[:], pos); err != nil {
			return
		}
		pos += 12
		n := le.Uint64(header[4:])
		if le.Uint32(header[:]) != uint32(id) || pos > size || n > uint64(size-pos) {
			return sections, 0, fmt.Errorf("wrong framing at section %d", id)
		}
		sections[id] = section{pos, int64(n)}
		pos += int64(n)
	}
	if size != pos || sections[1].size != 60 || sections[7].size != 87269 {
		return sections, 0, errors.New("unexpected file, header or contribution section size")
	}
	var params [60]byte
	if _, err = f.ReadAt(params[:], sections[1].offset); err != nil {
		return
	}
	power = le.Uint32(params[52:])
	if le.Uint32(params[:]) != 48 || !bytes.Equal(params[4:52], modulus[:]) || le.Uint32(params[56:]) != 23 || power > 23 || power < 1 {
		return sections, 0, errors.New("unexpected curve, power or ceremony power")
	}
	n := int64(1) << power
	sizes := map[int]int64{
		2: (2*n - 1) * 96, 3: n * 192, 4: n * 96, 5: n * 96, 6: 192,
		12: (4*n - 1) * 96, 13: (2*n - 1) * 192,
		14: (2*n - 1) * 96, 15: (2*n - 1) * 96,
	}
	for id, want := range sizes {
		if sections[id].size != want {
			return sections, 0, fmt.Errorf("wrong length for section %d", id)
		}
	}
	return sections, power, nil
}

// The ffjavascript LEMtoU encoder reverses each entire Fq or Fq2 coordinate
// after leaving Montgomery form. Reject alternative field representations.
func canonicalPoint(dst, src []byte, g2 bool) error {
	var x fp.Element
	allZero := true
	for off := 0; off < len(src); off += 48 {
		var borrow uint64
		for i := range x {
			x[i] = le.Uint64(src[off+8*i:])
			_, borrow = bits.Sub64(x[i], le.Uint64(modulus[8*i:]), borrow)
		}
		if borrow == 0 {
			return errors.New("noncanonical Montgomery coordinate")
		}
		if !x.IsZero() {
			allZero = false
		}
		out := off
		if g2 {
			if off/48%2 == 0 {
				out += 48
			} else {
				out -= 48
			}
		}
		buf := x.Bytes()
		copy(dst[out:], buf[:])
	}
	// LEMtoU maps affine (0,0) to an all-zero string. This SRS requires
	// nonzero monomials. No compressed flags are accepted or masked.
	if allZero {
		return errors.New("infinite monomial point")
	}
	return nil
}

func bind(f io.ReaderAt, size int64, truncated bool) (result, error) {
	start := time.Now()
	s, p, err := layout(f, size)
	if err != nil {
		return result{}, err
	}
	r := result{Power: p, Response: response41, Scope: "published full P23", Expected: challenge41}
	if truncated {
		r.Scope = "independent truncated snarkjs control"
		switch p {
		case 8:
			r.Expected = challenge08
		case 12:
			r.Expected = challenge12
		default:
			return r, errors.New("truncated control requires P08 or P12")
		}
	} else if p != 23 {
		return r, errors.New("full P23 required (use -truncated-control for P08 or P12)")
	}

	transcript := sha256.New()
	if _, err = io.CopyN(transcript, io.NewSectionReader(f, s[7].offset, s[7].size), s[7].size); err != nil {
		return r, err
	}
	if hex.EncodeToString(transcript.Sum(nil)) != contributionsSHA {
		return r, errors.New("Cardano #41 contribution section fingerprint mismatch")
	}
	h, err := blake2b.New512(nil)
	if err != nil {
		return r, err
	}
	seed, err := hex.DecodeString(response41)
	if err != nil {
		return r, err
	}
	h.Write(seed)
	raw := make([]byte, 192*512)
	canonical := make([]byte, len(raw))
	for id := 2; id <= 6; id++ {
		g2 := id == 3 || id == 6
		width := 96
		if g2 {
			width = 192
		}
		reader := io.NewSectionReader(f, s[id].offset, s[id].size)
		for offset := int64(0); offset < s[id].size; {
			length := int(min(int64(len(raw)), s[id].size-offset))
			if _, err = io.ReadFull(reader, raw[:length]); err != nil {
				return r, err
			}
			for i := 0; i < length; i += width {
				if err = canonicalPoint(canonical[i:i+width], raw[i:i+width], g2); err != nil {
					return r, fmt.Errorf("section %d point %d: %w", id, (offset+int64(i))/int64(width), err)
				}
			}
			h.Write(canonical[:length])
			offset += int64(length)
			r.MonomialBytes += int64(length)
		}
	}
	r.Computed = hex.EncodeToString(h.Sum(nil))
	r.Elapsed = time.Since(start).Seconds()
	if r.Computed != r.Expected {
		return r, fmt.Errorf("challenge mismatch: computed %s, expected %s", r.Computed, r.Expected)
	}
	return r, nil
}

func run() error {
	path := flag.String("ptau", "", "prepared Cardano powers of tau file")
	control := flag.Bool("truncated-control", false, "compare P08/P12 to the independently computed small-file snarkjs hash")
	flag.Parse()
	if *path == "" || flag.NArg() != 0 {
		return errors.New("usage: challenge -ptau FILE [-truncated-control]")
	}
	f, err := os.Open(*path)
	if err != nil {
		return err
	}
	defer f.Close()
	stat, err := f.Stat()
	if err != nil {
		return err
	}
	r, err := bind(f, stat.Size(), *control)
	if err != nil {
		return err
	}
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	return enc.Encode(r)
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
