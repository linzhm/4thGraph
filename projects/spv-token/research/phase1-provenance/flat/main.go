// Whole-prefix detached receipt for bounded transaction graph shapes.
package main

import (
	"bufio"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"math/big"
	"math/bits"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark-crypto/ecc/bls12-381/fr"
	g16 "github.com/consensys/gnark/backend/groth16/bls12-381"
	"github.com/consensys/gnark/constraint"
	bls "github.com/consensys/gnark/constraint/bls12-381"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	"github.com/consensys/gnark/logger"
	"github.com/consensys/gnark/std/algebra/emulated/sw_emulated"
	"github.com/consensys/gnark/std/math/emulated"
	"github.com/consensys/gnark/std/signature/ecdsa"
)

type FlatCircuit struct {
	Anchor     [32]frontend.Variable `gnark:",public"`
	Asset      [32]frontend.Variable `gnark:",public"`
	TargetTxID [32]frontend.Variable `gnark:",public"`
	TargetVout frontend.Variable     `gnark:",public"`
	Amount     frontend.Variable     `gnark:",public"`
	Revision   frontend.Variable     `gnark:",public"`
	Satoshis   frontend.Variable     `gnark:",public"`
	Owner      [33]frontend.Variable `gnark:",public"`

	Raw     [][]frontend.Variable
	OwnerY  []emulated.Element[emulated.Secp256k1Fp]
	OutputY []emulated.Element[emulated.Secp256k1Fp]
	marks   []mark
}
type mark struct {
	Step string `json:"step"`
	Rows int    `json:"cumulative_immediate_rows"`
}

func (c *FlatCircuit) mark(api frontend.API, label string) {
	// In gnark v0.16.5 the R1CS builder's Compile returns its current system.
	// Final deferred checks are installed by frontend.Compile after Define returns.
	builder, ok := api.Compiler().(frontend.Builder[constraint.U64])
	if !ok {
		// gnark's native test engine evaluates assertions without a constraint system.
		return
	}
	cs, err := builder.Compile()
	if err != nil {
		panic(err)
	}
	c.marks = append(c.marks, mark{label, cs.GetNbConstraints()})
}
func (c *FlatCircuit) Define(api frontend.API) error { return constrainTransactions(api, c) }

func fieldBits(api frontend.API, digits []frontend.Variable) []frontend.Variable {
	out := make([]frontend.Variable, 0, 8*len(digits))
	for i := len(digits) - 1; i >= 0; i-- {
		out = append(out, api.ToBinary(digits[i], 8)...)
	}
	return out
}

type coord = emulated.Secp256k1Fp
type ord = emulated.Secp256k1Fr

func secPoint(api frontend.API, encoded []frontend.Variable, y *emulated.Element[coord]) (*sw_emulated.AffinePoint[coord], error) {
	if len(encoded) != 33 {
		return nil, fmt.Errorf("compressed key width %d", len(encoded))
	}
	base, err := emulated.NewField[coord](api)
	if err != nil {
		return nil, err
	}
	curve, err := sw_emulated.New[coord, ord](api, sw_emulated.GetCurveParams[coord]())
	if err != nil {
		return nil, err
	}
	x := base.FromBits(fieldBits(api, encoded[1:])...)
	base.AssertIsInRange(x)
	base.AssertIsInRange(y)
	api.AssertIsEqual(encoded[0], api.Add(2, base.ToBitsCanonical(y)[0]))
	p := &sw_emulated.AffinePoint[coord]{X: *x, Y: *y}
	curve.AssertIsOnCurve(p)
	api.AssertIsEqual(api.And(base.IsZero(x), base.IsZero(y)), 0)
	return p, nil
}
func checkPubKey(api frontend.API, pub []frontend.Variable, y *emulated.Element[coord]) error {
	_, err := secPoint(api, pub, y)
	return err
}
func checkOwner(api frontend.API, digest, pub, r, s []frontend.Variable, y *emulated.Element[coord]) error {
	if len(digest) != 32 || len(r) != 32 || len(s) != 32 {
		return fmt.Errorf("digest/R/S width")
	}
	p, err := secPoint(api, pub, y)
	if err != nil {
		return err
	}
	f, err := emulated.NewField[ord](api)
	if err != nil {
		return err
	}
	sig := ecdsa.Signature[ord]{R: *f.FromBits(fieldBits(api, r)...), S: *f.FromBits(fieldBits(api, s)...)}
	f.AssertIsInRange(&sig.R)
	var order ord
	f.AssertIsLessOrEqual(&sig.S, f.NewElement(new(big.Int).Rsh(new(big.Int).Set(order.Modulus()), 1)))
	key := ecdsa.PublicKey[coord, ord](*p)
	key.Verify(api, sw_emulated.GetCurveParams[coord](), f.FromBits(fieldBits(api, digest)...), &sig)
	return nil
}

type claim struct {
	Stage    string  `json:"stage"`
	Anchor   string  `json:"anchor"`
	Asset    string  `json:"asset"`
	TxID     string  `json:"txid"`
	Vout     *uint32 `json:"vout"`
	Amount   *uint64 `json:"amount"`
	Revision *uint32 `json:"revision"`
	Satoshis *uint64 `json:"satoshis"`
	Owner    string  `json:"owner"`
}

func decodeBytes(s string, out []frontend.Variable, reverse bool) error {
	b, err := hex.DecodeString(s)
	if err != nil || len(b) != len(out) {
		return fmt.Errorf("expected %d byte hex", len(out))
	}
	for i := range b {
		j := i
		if reverse {
			j = len(b) - 1 - i
		}
		out[i] = int(b[j])
	}
	return nil
}
func (p claim) public(stage string) (*FlatCircuit, error) {
	if p.Stage != stage || (stage != "merge" && stage != "next" && stage != "roll") || p.Vout == nil || p.Amount == nil || p.Revision == nil || p.Satoshis == nil {
		return nil, fmt.Errorf("stage or missing output fields")
	}
	if *p.Vout > 1 || *p.Amount == 0 || *p.Satoshis > 2100000000000000 {
		return nil, fmt.Errorf("invalid target vout, amount or satoshis")
	}
	c := new(FlatCircuit)
	for _, part := range []struct {
		s       string
		dst     []frontend.Variable
		reverse bool
	}{
		{p.Anchor, c.Anchor[:], true}, {p.Asset, c.Asset[:], false}, {p.TxID, c.TargetTxID[:], true}, {p.Owner, c.Owner[:], false},
	} {
		if err := decodeBytes(part.s, part.dst, part.reverse); err != nil {
			return nil, err
		}
	}
	if c.Owner[0] != 2 && c.Owner[0] != 3 {
		return nil, fmt.Errorf("invalid compressed owner")
	}
	c.TargetVout, c.Amount, c.Revision, c.Satoshis = *p.Vout, *p.Amount, *p.Revision, *p.Satoshis
	return c, nil
}
func uintWitness(x frontend.Variable) uint64 {
	n, ok := new(big.Int).SetString(fmt.Sprint(x), 10)
	if !ok || !n.IsUint64() {
		panic("invalid numeric witness")
	}
	return n.Uint64()
}
func encodeBytes(vars []frontend.Variable, reverse bool) string {
	b := make([]byte, len(vars))
	for i, v := range vars {
		n := uintWitness(v)
		if n > 255 {
			panic("invalid byte")
		}
		j := i
		if reverse {
			j = len(vars) - 1 - i
		}
		b[j] = byte(n)
	}
	return hex.EncodeToString(b)
}
func claimFrom(a *FlatCircuit, stage string) claim {
	v, r := uint32(uintWitness(a.TargetVout)), uint32(uintWitness(a.Revision))
	q, s := uintWitness(a.Amount), uintWitness(a.Satoshis)
	return claim{stage, encodeBytes(a.Anchor[:], true), encodeBytes(a.Asset[:], false), encodeBytes(a.TargetTxID[:], true), &v, &q, &r, &s, encodeBytes(a.Owner[:], false)}
}
func newShape(stage string) (*FlatCircuit, error) {
	lens := []int{373, 252, 252, 608}
	auth, unspent := 5, 2
	switch stage {
	case "merge":
	case "next":
		lens = append(lens, 380)
		auth, unspent = 6, 3
	case "roll":
		lens = append(lens, 380, 380)
		auth, unspent = 7, 4
	default:
		return nil, fmt.Errorf("unknown stage %q", stage)
	}
	c := &FlatCircuit{OwnerY: make([]emulated.Element[coord], auth), OutputY: make([]emulated.Element[coord], unspent)}
	for _, n := range lens {
		c.Raw = append(c.Raw, make([]frontend.Variable, n))
	}
	return c, nil
}
func writeJSON(path string, v any) error {
	b, err := json.MarshalIndent(v, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(path, append(b, '\n'), 0644)
}
func bytesOf(obj io.WriterTo) ([]byte, error) {
	var b bytes.Buffer
	_, err := obj.WriteTo(&b)
	return b.Bytes(), err
}
func checksum(b []byte) string { return fmt.Sprintf("%x", sha256.Sum256(b)) }
func rssKiB() uint64 {
	f, err := os.Open("/proc/self/status")
	if err != nil {
		return 0
	}
	defer f.Close()
	scan := bufio.NewScanner(f)
	for scan.Scan() {
		line := strings.Fields(scan.Text())
		if len(line) == 3 && line[0] == "VmHWM:" {
			n, _ := strconv.ParseUint(line[1], 10, 64)
			return n
		}
	}
	return 0
}

type args struct {
	Mode, Stage, Fixture, Out, Claim, VK, Pin, Proof string
	Vout                                             int
}

func verify(args args) error {
	raw, err := os.ReadFile(args.Claim)
	if err != nil {
		return err
	}
	d := json.NewDecoder(bytes.NewReader(raw))
	d.DisallowUnknownFields()
	var p claim
	if err = d.Decode(&p); err != nil {
		return err
	}
	if err = d.Decode(new(any)); err != io.EOF {
		return fmt.Errorf("trailing public claim")
	}
	c, err := p.public(args.Stage)
	if err != nil {
		return err
	}
	field := ecc.BLS12_381.ScalarField()
	pub, err := frontend.NewWitness(c, field, frontend.PublicOnly())
	if err != nil {
		return err
	}
	vkBytes, err := os.ReadFile(args.VK)
	if err != nil {
		return err
	}
	if checksum(vkBytes) != args.Pin {
		return fmt.Errorf("pinned VK digest mismatch")
	}
	var vk g16.VerifyingKey
	n, err := vk.ReadFrom(bytes.NewReader(vkBytes))
	if err != nil {
		return err
	}
	if n != int64(len(vkBytes)) {
		return fmt.Errorf("unexpected trailing VK data")
	}
	pb, err := os.ReadFile(args.Proof)
	if err != nil {
		return err
	}
	var proof g16.Proof
	n, err = proof.ReadFrom(bytes.NewReader(pb))
	if err != nil {
		return err
	}
	if n != int64(len(pb)) {
		return fmt.Errorf("unexpected trailing proof data")
	}
	start := time.Now()
	if err = g16.Verify(&proof, &vk, pub.Vector().(fr.Vector)); err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(map[string]any{"stage": args.Stage, "accepted": true, "history": "bounded authorized ancestry", "chain_inclusion": "unknown", "current_unspent": "unknown", "verify_s": time.Since(start).Seconds()})
}
func produce(args args) error {
	if args.Mode != "size" && args.Mode != "prove" {
		return fmt.Errorf("mode must be verify, size or prove")
	}
	shape, err := newShape(args.Stage)
	if err != nil {
		return err
	}
	if err = os.MkdirAll(args.Out, 0755); err != nil {
		return err
	}
	field := ecc.BLS12_381.ScalarField()
	start := time.Now()
	cs, err := frontend.Compile(field, r1cs.NewBuilder, shape)
	if err != nil {
		return err
	}
	ct := time.Since(start).Seconds()
	r := cs.(*bls.R1CS)
	rows := r.GetNbConstraints()
	domain := uint64(1) << bits.Len(uint(rows-1))
	report := map[string]any{"stage": args.Stage, "rows": rows, "domain": domain, "compile_s": ct, "marks": shape.marks, "peak_rss_kib": rssKiB(), "public_elements": r.GetNbPublicVariables() - 1, "GOMAXPROCS": runtime.GOMAXPROCS(0), "go": runtime.Version()}
	save := func() error { return writeJSON(filepath.Join(args.Out, "results.json"), report) }
	if err = save(); err != nil {
		return err
	}
	fmt.Fprintf(os.Stderr, "%s: %d constraints, domain %d, peak RSS %d KiB\n", args.Stage, rows, domain, rssKiB())
	if args.Mode == "size" {
		return nil
	}
	if domain > 1<<22 {
		return fmt.Errorf("full circuit exceeds 2^22 domain: %d", domain)
	}
	assignment, err := loadFlat(args.Fixture, args.Stage, args.Vout)
	if err != nil {
		return err
	}
	full, err := frontend.NewWitness(assignment, field)
	if err != nil {
		return err
	}
	pub, err := full.Public()
	if err != nil {
		return err
	}
	fw, err := bytesOf(full)
	if err != nil {
		return err
	}
	report["encoded_witness_bytes"] = len(fw)
	pw, err := bytesOf(pub)
	if err != nil {
		return err
	}
	report["public_witness_bytes"] = len(pw)
	receipt := claimFrom(assignment, args.Stage)
	// Check the receiver's independent claim codec before committing resources to setup.
	check, err := receipt.public(args.Stage)
	if err != nil {
		return err
	}
	independent, err := frontend.NewWitness(check, field, frontend.PublicOnly())
	if err != nil {
		return err
	}
	ib, err := bytesOf(independent)
	if err != nil {
		return err
	}
	if !bytes.Equal(ib, pw) {
		return fmt.Errorf("public codec mismatch")
	}
	var pk g16.ProvingKey
	var vk g16.VerifyingKey
	runtime.GC()
	start = time.Now()
	if err = g16.Setup(r, &pk, &vk); err != nil {
		return err
	}
	report["setup_s"] = time.Since(start).Seconds()
	report["peak_rss_kib"] = rssKiB()
	if err = save(); err != nil {
		return err
	}
	fmt.Fprintln(os.Stderr, "test-only setup complete, starting prover")
	start = time.Now()
	proof, err := g16.Prove(r, &pk, full)
	if err != nil {
		return err
	}
	report["prove_s"] = time.Since(start).Seconds()
	start = time.Now()
	if err = g16.Verify(proof, &vk, pub.Vector().(fr.Vector)); err != nil {
		return err
	}
	report["verify_s"] = time.Since(start).Seconds()
	pb, err := bytesOf(proof)
	if err != nil {
		return err
	}
	vb, err := bytesOf(&vk)
	if err != nil {
		return err
	}
	report["proof_bytes"], report["vk_bytes"], report["vk_sha256"], report["proof_sha256"] = len(pb), len(vb), checksum(vb), checksum(pb)
	report["peak_rss_kib"], report["commitment_keys"] = rssKiB(), len(pk.CommitmentKeys)
	for name, b := range map[string][]byte{"proof.bin": pb, "vk.bin": vb, "public.wtns": pw} {
		if err = os.WriteFile(filepath.Join(args.Out, name), b, 0644); err != nil {
			return err
		}
	}
	if err = writeJSON(filepath.Join(args.Out, "claim.json"), receipt); err != nil {
		return err
	}
	return save()
}

var localMode func(args) error
var authRecMode func(args) error
var bnRollMode func(args) error

func main() {
	a := args{}
	flag.StringVar(&a.Mode, "mode", "size", "size, prove or verify")
	flag.StringVar(&a.Stage, "stage", "merge", "merge, next or roll, each bound to a distinct VK")
	flag.StringVar(&a.Fixture, "fixture", "../versions/lab-v1/reference.json", "ancestry bytes for the prover")
	flag.IntVar(&a.Vout, "vout", 1, "output index for the proof")
	flag.StringVar(&a.Out, "out", "/tmp/flat-receipt", "output directory for a single stage")
	flag.StringVar(&a.Claim, "claim", "", "independent receiver claim JSON")
	flag.StringVar(&a.VK, "vk", "", "verification key file")
	flag.StringVar(&a.Pin, "vk-sha256", "", "approved verification key SHA-256 in lowercase hex")
	flag.StringVar(&a.Proof, "proof", "", "detached proof file")
	flag.Parse()
	logger.Disable()
	var err error
	if strings.HasPrefix(a.Mode, "bn-") && bnRollMode != nil {
		err = bnRollMode(a)
	} else if strings.HasPrefix(a.Mode, "authrec-") && authRecMode != nil {
		err = authRecMode(a)
	} else if strings.HasPrefix(a.Mode, "local-") && localMode != nil {
		err = localMode(a)
	} else if a.Mode == "verify" {
		err = verify(a)
	} else {
		err = produce(a)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
