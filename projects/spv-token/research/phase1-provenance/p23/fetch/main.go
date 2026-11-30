// Fetch and check the two pinned public Cardano PPOT profiles using Go's standard library.
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"hash/crc64"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"syscall"
	"time"
)

const (
	bucket        = "https://cardano-trusted-setup-test.s3.us-east-2.amazonaws.com/Cardano-PPOT-Results/"
	section7Hash  = "b4068ec9630df62f5426e50041968ac56f1878e1a4853c82ef1e837a32e52a67"
	challenge41   = "5b77b8a8f1d5bf729a169ba6cfcbed9d5dc9e1e9a79748f07a9950a242f3fa1fbb6236f755328c9b708eed517a710b43c89c0de0d0ccaab261f4409d265390e9"
	beacon41      = "52465f4578e7e8f8d673676569d0798366f7ab2d12fcd79af15a23616374ea05"
	basePrime     = "1a0111ea397fe69a4b1ba7b6434bacd764774b84f38512bf6730d2a0f6b0f6241eabfffeb153ffffb9feffffffffaaab"
	reflectedNVME = 0x9a6c9329ac4bc9b5
)

type profile struct {
	name, etag, crc, knownSHA string
	size                      int64
}

// ETags and CRCs came from S3 HEAD. Whole-file SHA values are local observations.
var profiles = map[int]profile{
	8: {
		name: "pot23_final_08.ptau", size: 529457,
		etag: `"a6e236b08a72620ef11003fb4660c5b4"`, crc: "zTN44i75t80=",
		knownSHA: "02b168f8025b2cc687d1d21274706f283fef7594c721e44ba2f17ef5aac397aa",
	},
	23: {
		name: "pot23_final.ptau", size: 14495601713,
		etag: `"c41dfb409388d310dc88994b9befae2e-844"`, crc: "kNRZFqB6Pho=",
		knownSHA: "36121be2653a5d63c29cac5d99ac550953e25283c2654356c080dea2bf1b59b6",
	},
}

type report struct {
	Path            string  `json:"path"`
	Power           int     `json:"power"`
	Bytes           int64   `json:"bytes"`
	OriginalBytes   int64   `json:"bytes_present_at_start"`
	Downloaded      int64   `json:"downloaded_object_bytes"`
	Reused          bool    `json:"reused_complete_file"`
	SHA             string  `json:"local_sha256"`
	CRC             string  `json:"crc64nvme_base64"`
	ETag            string  `json:"pinned_etag"`
	ChecksumSource  string  `json:"checksum_source"`
	Section7        string  `json:"section7_sha256"`
	Challenge       string  `json:"final_challenge_blake2b512"`
	Beacon          string  `json:"cardano_beacon"`
	MathChecked     bool    `json:"group_powers_and_lagrange_mathematically_checked"`
	DownloadSeconds float64 `json:"download_wall_s"`
	VerifySeconds   float64 `json:"local_check_wall_s"`
	WallSeconds     float64 `json:"total_wall_s"`
	RSS             int64   `json:"peak_rss_kib_linux"`
}

func checkHeader(client *http.Client, p profile) error {
	r, err := http.NewRequest(http.MethodHead, bucket+p.name, nil)
	if err != nil {
		return err
	}
	r.Header.Set("x-amz-checksum-mode", "ENABLED")
	res, err := client.Do(r)
	if err != nil {
		return err
	}
	defer res.Body.Close()
	etag := res.Header.Get("ETag")
	kind := res.Header.Get("x-amz-checksum-type")
	checksum := res.Header.Get("x-amz-checksum-crc64nvme")
	if res.StatusCode != http.StatusOK || res.ContentLength != p.size ||
		etag != p.etag || kind != "FULL_OBJECT" || checksum != p.crc {
		return fmt.Errorf("unexpected published metadata: HTTP %d, length %d, ETag %q, checksum %s/%s",
			res.StatusCode, res.ContentLength, etag, kind, checksum)
	}
	return nil
}

func getRange(client *http.Client, p profile, dst *os.File, start, end int64) (int64, bool, error) {
	r, err := http.NewRequest(http.MethodGet, bucket+p.name, nil)
	if err != nil {
		return 0, false, err
	}
	r.Header.Set("If-Match", p.etag)
	r.Header.Set("Range", fmt.Sprintf("bytes=%d-%d", start, end))
	r.Header.Set("Accept-Encoding", "identity")
	res, err := client.Do(r)
	if err != nil {
		return 0, true, err
	}
	defer res.Body.Close()
	want := fmt.Sprintf("bytes %d-%d/%d", start, end, p.size)
	contentRange, etag := res.Header.Get("Content-Range"), res.Header.Get("ETag")
	if res.StatusCode != http.StatusPartialContent || contentRange != want ||
		etag != p.etag || res.ContentLength != end-start+1 {
		err := fmt.Errorf("range %s returned HTTP %d, Content-Range %q, length %d, ETag %q",
			want, res.StatusCode, contentRange, res.ContentLength, etag)
		return 0, res.StatusCode >= 500 || res.StatusCode == 429, err
	}
	// The HTTP length is checked before writing. A short body retains only its received prefix.
	n, err := io.CopyN(dst, res.Body, end-start+1)
	return n, errors.Is(err, io.EOF) || errors.Is(err, io.ErrUnexpectedEOF), err
}

func download(client *http.Client, p profile, f *os.File, start, chunk int64) error {
	if _, err := f.Seek(start, io.SeekStart); err != nil {
		return err
	}
	pos := start
	for failures := 0; pos < p.size; {
		end := pos + chunk - 1
		if end >= p.size {
			end = p.size - 1
		}
		n, retry, err := getRange(client, p, f, pos, end)
		pos += n
		if err != nil {
			if !retry || failures >= 3 {
				return fmt.Errorf("stopped at %d bytes: %w", pos, err)
			}
			failures++
			time.Sleep(time.Second << uint(failures-1))
			continue
		}
		if err = f.Sync(); err != nil {
			return err
		}
		failures = 0
		if pos/(512<<20) != (pos-n)/(512<<20) || pos == p.size {
			fmt.Fprintf(os.Stderr, "received %d/%d bytes\n", pos, p.size)
		}
	}
	return nil
}

func parseContributions(b []byte) error {
	le := binary.LittleEndian
	if len(b) < 4 || le.Uint32(b) != 41 {
		return fmt.Errorf("expected 41 contributions")
	}
	at := 4
	const recordPrefix = 3*96 + 2*192 + 6*96 + 3*192 + 216
	for j := 1; j <= 41; j++ {
		at += recordPrefix
		if at+72 > len(b) {
			return fmt.Errorf("short contribution %d", j)
		}
		challenge, kind, length := b[at:at+64], le.Uint32(b[at+64:]), int(le.Uint32(b[at+68:]))
		at += 72
		if length > len(b)-at {
			return fmt.Errorf("short contribution parameters")
		}
		if j == 41 {
			name := []byte("Final Beacon: Hash of Cardano block number 12637381")
			expected := append([]byte{1, byte(len(name))}, name...)
			beacon, _ := hex.DecodeString(beacon41)
			expected = append(expected, 2, 10, 3, 32)
			expected = append(expected, beacon...)
			if hex.EncodeToString(challenge) != challenge41 || kind != 1 || !bytes.Equal(b[at:at+length], expected) {
				return fmt.Errorf("final contribution differs from published beacon and challenge")
			}
		}
		at += length
	}
	if at != len(b) {
		return fmt.Errorf("trailing contribution bytes")
	}
	return nil
}

func verifyLayout(f *os.File, power int, total int64) error {
	var hdr [84]byte
	if _, err := f.ReadAt(hdr[:], 0); err != nil {
		return err
	}
	le := binary.LittleEndian
	var q [48]byte
	for i := range q {
		q[i] = hdr[75-i]
	}
	if string(hdr[:4]) != "ptau" || le.Uint32(hdr[4:]) != 1 || le.Uint32(hdr[8:]) != 11 ||
		le.Uint32(hdr[24:]) != 48 || hex.EncodeToString(q[:]) != basePrime ||
		le.Uint32(hdr[76:]) != uint32(power) || le.Uint32(hdr[80:]) != 23 {
		return fmt.Errorf("unexpected field, power or file header")
	}
	n := int64(1) << power
	sections := []struct {
		id   uint32
		size int64
	}{
		{1, 60}, {2, (2*n - 1) * 96}, {3, n * 192},
		{4, n * 96}, {5, n * 96}, {6, 192}, {7, 87269},
		{12, (4*n - 1) * 96}, {13, (2*n - 1) * 192},
		{14, (2*n - 1) * 96}, {15, (2*n - 1) * 96},
	}
	offset := int64(12)
	for _, s := range sections {
		var h [12]byte
		if _, err := f.ReadAt(h[:], offset); err != nil {
			return err
		}
		if le.Uint32(h[:]) != s.id || le.Uint64(h[4:]) != uint64(s.size) {
			return fmt.Errorf("unexpected header for section %d", s.id)
		}
		offset += 12
		if s.id == 7 {
			c := make([]byte, s.size)
			if _, err := f.ReadAt(c, offset); err != nil {
				return err
			}
			if fmt.Sprintf("%x", sha256.Sum256(c)) != section7Hash {
				return fmt.Errorf("contribution section fingerprint mismatch")
			}
			if err := parseContributions(c); err != nil {
				return err
			}
		}
		offset += s.size
	}
	if offset != total {
		return fmt.Errorf("section lengths do not cover object")
	}
	return nil
}

func verifyFile(f *os.File, p profile, power int, r *report) error {
	start := time.Now()
	st, err := f.Stat()
	if err != nil {
		return err
	}
	if !st.Mode().IsRegular() || st.Size() != p.size {
		return fmt.Errorf("expected regular file with %d bytes, found %d", p.size, st.Size())
	}
	if err = verifyLayout(f, power, p.size); err != nil {
		return err
	}
	table := crc64.MakeTable(reflectedNVME)
	if crc64.Checksum([]byte("123456789"), table) != 0xae8b14860a799888 {
		return fmt.Errorf("CRC-64/NVME self-check failed")
	}
	sh, crc := sha256.New(), crc64.New(table)
	if _, err = f.Seek(0, io.SeekStart); err != nil {
		return err
	}
	n, err := io.CopyBuffer(io.MultiWriter(sh, crc), f, make([]byte, 1<<20))
	if err != nil {
		return err
	}
	r.SHA, r.CRC = hex.EncodeToString(sh.Sum(nil)), base64.StdEncoding.EncodeToString(crc.Sum(nil))
	if n != p.size || r.CRC != p.crc || (p.knownSHA != "" && r.SHA != p.knownSHA) {
		return fmt.Errorf("full-file check failed (bytes %d, CRC %s, SHA256 %s)", n, r.CRC, r.SHA)
	}
	r.Section7, r.Challenge, r.Beacon = section7Hash, challenge41, beacon41
	r.VerifySeconds = time.Since(start).Seconds()
	return nil
}

func run(out string, power int, chunk int64) (*report, error) {
	start := time.Now()
	p, ok := profiles[power]
	if out == "" || !ok || chunk < 1 || chunk > 256<<20 {
		return nil, fmt.Errorf("specify --out FILE, --power 8 or 23 and --chunk-bytes within [1,268435456]")
	}
	out, err := filepath.Abs(out)
	if err != nil {
		return nil, err
	}
	if err = os.MkdirAll(filepath.Dir(out), 0755); err != nil {
		return nil, err
	}
	lock, err := os.OpenFile(out+".fetch.lock", os.O_CREATE|os.O_RDWR, 0600)
	if err != nil {
		return nil, err
	}
	defer lock.Close()
	if err = syscall.Flock(int(lock.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		return nil, fmt.Errorf("acquiring %s.fetch.lock: %w", out, err)
	}
	r := &report{Path: out, Power: power, Bytes: p.size, ETag: p.etag}
	f, err := os.Open(out)
	if err == nil {
		defer f.Close()
		r.Reused, r.OriginalBytes, r.ChecksumSource = true, p.size, "pinned upstream HEAD FULL_OBJECT CRC64NVME"
		if err = verifyFile(f, p, power, r); err != nil {
			return nil, fmt.Errorf("checking existing file %s: %w", out, err)
		}
	} else {
		if !errors.Is(err, os.ErrNotExist) {
			return nil, err
		}
		client := &http.Client{Timeout: 3 * time.Minute}
		if err = checkHeader(client, p); err != nil {
			return nil, err
		}
		r.ChecksumSource = "fresh upstream HEAD equals pinned FULL_OBJECT CRC64NVME"
		part := out + ".part"
		f, err := os.OpenFile(part, os.O_CREATE|os.O_RDWR, 0600)
		if err != nil {
			return nil, err
		}
		defer f.Close()
		st, err := f.Stat()
		if err != nil {
			return nil, err
		}
		if !st.Mode().IsRegular() || st.Size() > p.size {
			return nil, fmt.Errorf("unexpected partial file %s", part)
		}
		r.OriginalBytes = st.Size()
		fmt.Fprintf(os.Stderr, "starting %s at %d/%d bytes (%s)\n", time.Now().UTC().Format(time.RFC3339), r.OriginalBytes, p.size, part)
		t := time.Now()
		if err = download(client, p, f, r.OriginalBytes, chunk); err != nil {
			return nil, fmt.Errorf("partial file kept at %s: %w", part, err)
		}
		r.DownloadSeconds = time.Since(t).Seconds()
		r.Downloaded = p.size - r.OriginalBytes
		if err = verifyFile(f, p, power, r); err != nil {
			return nil, fmt.Errorf("unpublished file kept at %s: %w", part, err)
		}
		// Publish only the checked inode, without replacing an existing destination.
		if err = os.Link(part, out); err != nil {
			return nil, err
		}
		if err = os.Remove(part); err != nil {
			return nil, err
		}
	}
	var ru syscall.Rusage
	if err = syscall.Getrusage(syscall.RUSAGE_SELF, &ru); err != nil {
		return nil, err
	}
	r.RSS, r.WallSeconds = ru.Maxrss, time.Since(start).Seconds()
	return r, nil
}

func main() {
	out := flag.String("out", "", "destination for the checked artifact")
	power := flag.Int("power", 23, "approved Cardano profile (8 or 23)")
	chunk := flag.Int64("chunk-bytes", 64<<20, "maximum bytes in each Range request")
	flag.Parse()
	r, err := run(*out, *power, *chunk)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	if err = enc.Encode(r); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
