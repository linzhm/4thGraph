// Package phase1bridge reads the monomial sections of a BLS12-381 snarkjs
// ptau file. gnark computes its own Lagrange evaluations at Phase 2.
package phase1bridge

import (
	"bufio"
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"fmt"
	"io"
	"log"
	"os"

	curve "github.com/consensys/gnark-crypto/ecc/bls12-381"
	"github.com/consensys/gnark-crypto/ecc/bls12-381/fp"

	phase "github.com/consensys/gnark/backend/groth16/bls12-381/mpcsetup"
)

type Metadata struct {
	FileBytes     int64  `json:"ptau_bytes"`
	SHA256        string `json:"ptau_sha256"`
	Power         uint32 `json:"file_power"`
	CeremonyPower uint32 `json:"ceremony_power"`
	Domain        uint64 `json:"imported_domain"`
}

var le = binary.LittleEndian
var modulusLE = func() [48]byte {
	var b [48]byte
	fp.Modulus().FillBytes(b[:])
	for i := 0; i < len(b)/2; i++ {
		b[i], b[len(b)-1-i] = b[len(b)-1-i], b[i]
	}
	return b
}()

// Both implementations store Fp coordinates as Montgomery residues with
// R = 2^384. Check the raw integer is canonical before importing its words.
func montgomery(raw []byte, x *fp.Element) error {
	for i := len(x) - 1; i >= 0; i-- {
		limb := le.Uint64(raw[8*i:])
		mod := le.Uint64(modulusLE[8*i:])
		if limb < mod {
			break
		}
		if limb > mod || i == 0 {
			return fmt.Errorf("noncanonical Montgomery coordinate")
		}
	}
	for i := range x {
		x[i] = le.Uint64(raw[8*i:])
	}
	return nil
}

func g1(raw []byte, p *curve.G1Affine) error {
	if err := montgomery(raw[:48], &p.X); err != nil {
		return err
	}
	if err := montgomery(raw[48:], &p.Y); err != nil {
		return err
	}
	if p.IsInfinity() || !p.IsOnCurve() || !p.IsInSubGroup() {
		return fmt.Errorf("invalid G1 SRS point")
	}
	return nil
}

func g2(raw []byte, p *curve.G2Affine) error {
	for i, x := range []*fp.Element{&p.X.A0, &p.X.A1, &p.Y.A0, &p.Y.A1} {
		if err := montgomery(raw[48*i:48*(i+1)], x); err != nil {
			return err
		}
	}
	if p.IsInfinity() || !p.IsOnCurve() || !p.IsInSubGroup() {
		return fmt.Errorf("invalid G2 SRS point")
	}
	return nil
}

type Prepared struct {
	Tau1, Alpha1, Beta1 []curve.G1Affine
	Tau2                []curve.G2Affine
}

// Load imports a domain prefix and authenticates all bytes with the supplied pin.
func Load(path string, pin string, domain uint64) (*phase.SrsCommons, Metadata, error) {
	return load(path, pin, domain, nil)
}

// LoadPrepared also decodes one domain block from each prepared section. The
// returned table order belongs to ffjavascript until independently checked.
func LoadPrepared(path, pin string, domain uint64, out *Prepared) (*phase.SrsCommons, Metadata, error) {
	if out == nil {
		return nil, Metadata{}, fmt.Errorf("prepared destination required")
	}
	return load(path, pin, domain, out)
}

func load(path string, pin string, domain uint64, prepared *Prepared) (*phase.SrsCommons, Metadata, error) {
	var meta Metadata
	if domain < 2 || domain&(domain-1) != 0 {
		return nil, meta, fmt.Errorf("domain must be a power of two >=2")
	}
	digest, err := hex.DecodeString(pin)
	if err != nil || len(digest) != sha256.Size {
		return nil, meta, fmt.Errorf("require 32-byte approved ptau SHA-256")
	}
	f, err := os.Open(path)
	if err != nil {
		return nil, meta, err
	}
	defer f.Close()
	stat, err := f.Stat()
	if err != nil {
		return nil, meta, err
	}
	meta.FileBytes = stat.Size()
	h := sha256.New()
	r := bufio.NewReaderSize(io.TeeReader(f, h), 1<<20)
	var prefix [12]byte
	if _, err = io.ReadFull(r, prefix[:]); err != nil {
		return nil, meta, err
	}
	count := le.Uint32(prefix[8:])
	if string(prefix[:4]) != "ptau" || le.Uint32(prefix[4:]) != 1 || (count != 7 && count != 11) {
		return nil, meta, fmt.Errorf("expected snarkjs v1 monomial or prepared file")
	}
	if prepared != nil && count != 11 {
		return nil, meta, fmt.Errorf("prepared sections required")
	}
	ids := []uint32{1, 2, 3, 4, 5, 6, 7, 12, 13, 14, 15}
	var commons phase.SrsCommons
	var n uint64
	remaining := stat.Size() - int64(len(prefix))
	for _, id := range ids[:count] {
		var header [12]byte
		if _, err = io.ReadFull(r, header[:]); err != nil {
			return nil, meta, err
		}
		length := le.Uint64(header[4:])
		remaining -= int64(len(header))
		if le.Uint32(header[:]) != id || remaining < 0 || length > uint64(remaining) {
			return nil, meta, fmt.Errorf("invalid section %d or file length", id)
		}
		remaining -= int64(length)
		section := &io.LimitedReader{R: r, N: int64(length)}
		log.Printf("Phase 1 section %d begins (%d bytes)", id, length)
		switch id {
		case 1:
			var b [60]byte
			if length != uint64(len(b)) {
				return nil, meta, fmt.Errorf("unexpected ptau header size")
			}
			if _, err = io.ReadFull(section, b[:]); err != nil {
				return nil, meta, err
			}
			if le.Uint32(b[:4]) != 48 || !bytes.Equal(b[4:52], modulusLE[:]) {
				return nil, meta, fmt.Errorf("ptau must be BLS12-381")
			}
			meta.Power = le.Uint32(b[52:56])
			meta.CeremonyPower = le.Uint32(b[56:])
			if meta.CeremonyPower > 32 || meta.Power > meta.CeremonyPower || meta.Power < 1 {
				return nil, meta, fmt.Errorf("invalid file or ceremony power")
			}
			n = uint64(1) << meta.Power
			if domain > n {
				return nil, meta, fmt.Errorf("requested domain %d exceeds file size %d", domain, n)
			}
			meta.Domain = domain
		case 2, 4, 5:
			total, want := n, domain
			if id == 2 {
				total, want = 2*n-1, 2*domain-1
			}
			if length != total*96 {
				return nil, meta, fmt.Errorf("wrong G1 section %d length", id)
			}
			points := make([]curve.G1Affine, want)
			if err = decodeG1Batch(section, points); err != nil {
				return nil, meta, fmt.Errorf("section %d: %w", id, err)
			}
			switch id {
			case 2:
				commons.G1.Tau = points
			case 4:
				commons.G1.AlphaTau = points
			case 5:
				commons.G1.BetaTau = points
			}
		case 3, 6:
			total, want := n, domain
			if id == 6 {
				total, want = 1, 1
			}
			if length != total*192 {
				return nil, meta, fmt.Errorf("wrong G2 section %d length", id)
			}
			points := make([]curve.G2Affine, want)
			if err = decodeG2Batch(section, points); err != nil {
				return nil, meta, fmt.Errorf("section %d: %w", id, err)
			}
			if id == 3 {
				commons.G2.Tau = points
			} else {
				commons.G2.Beta = points[0]
			}
		case 7:
			if length < 4 {
				return nil, meta, fmt.Errorf("missing contribution count")
			}
		case 12, 13, 14, 15:
			expected := (2*n - 1) * 96
			if id == 12 {
				expected = (4*n - 1) * 96
			}
			if id == 13 {
				expected = (2*n - 1) * 192
			}
			if length != expected {
				return nil, meta, fmt.Errorf("wrong prepared section %d length", id)
			}
			if prepared != nil {
				pointBytes := 96
				if id == 13 {
					pointBytes = 192
				}
				// Each prepared section concatenates size 1,2,4,... IFFT tables.
				if _, err = io.CopyN(io.Discard, section, int64(domain-1)*int64(pointBytes)); err != nil {
					return nil, meta, err
				}
				if id == 13 {
					prepared.Tau2 = make([]curve.G2Affine, domain)
					if err = decodeG2Batch(section, prepared.Tau2); err != nil {
						return nil, meta, fmt.Errorf("section %d: %w", id, err)
					}
				} else {
					points := make([]curve.G1Affine, domain)
					if err = decodeG1Batch(section, points); err != nil {
						return nil, meta, fmt.Errorf("section %d: %w", id, err)
					}
					switch id {
					case 12:
						prepared.Tau1 = points
					case 14:
						prepared.Alpha1 = points
					case 15:
						prepared.Beta1 = points
					}
				}
			}
		}
		if _, err = io.Copy(io.Discard, section); err != nil {
			return nil, meta, err
		}
		if section.N != 0 {
			return nil, meta, io.ErrUnexpectedEOF
		}
	}
	if remaining != 0 {
		return nil, meta, fmt.Errorf("trailing ptau bytes")
	}
	if !bytes.Equal(h.Sum(nil), digest) {
		return nil, meta, fmt.Errorf("ptau SHA-256 mismatch")
	}
	meta.SHA256 = hex.EncodeToString(digest)
	_, _, generator1, generator2 := curve.Generators()
	if !commons.G1.Tau[0].Equal(&generator1) || !commons.G2.Tau[0].Equal(&generator2) {
		return nil, meta, fmt.Errorf("base generators disagree with canonical BLS12-381 generators")
	}
	log.Printf("complete ptau SHA-256 matches; checking monomial powers")
	if err = checkMonomial(&commons); err != nil {
		return nil, meta, err
	}
	return &commons, meta, nil
}
