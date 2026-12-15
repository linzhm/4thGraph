package namespace_test

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"github.com/bsv-blockchain/go-sdk/chainhash"
	"github.com/bsv-blockchain/go-sdk/overlay"
	"github.com/bsv-blockchain/go-sdk/overlay/lookup"
	"github.com/bsv-blockchain/go-sdk/transaction"
	bm "github.com/lightwebinc/bcommon/module"
	"github.com/lightwebinc/overlay-engine/pkg/hosttest"
	"github.com/lightwebinc/overlay-engine/pkg/module"
	"os"
	"os/exec"
	"path/filepath"
	"sync"
	"testing"
	"time"
)

const name = "api.pay.mo"

type raw = json.RawMessage
type snapshot struct {
	Heads [2][2]raw
}
type service struct {
	sync.Mutex
	snapshot
	active, source, reads, size, calls int
	leases                             map[string]string
	records                            map[[3]string]any
}

// Test-only capture of the service constructed during each sequential mount.
var mounted *service

func init() {
	module.Register("namespace", module.Adapt(func(bm.Host) (bm.Module, error) {
		x := &service{leases: map[string]string{}, records: map[[3]string]any{}}
		b, e := os.ReadFile(os.Getenv("NS_HEADS"))
		if e != nil {
			return bm.Module{}, e
		}
		if e = json.Unmarshal(b, &x.Heads); e != nil {
			return bm.Module{}, e
		}
		mounted = x
		return bm.Module{Topics: map[string]bm.TopicManager{"tm_namespace": x}, Lookups: map[string]bm.LookupService{"ls_namespace": x}}, nil
	}))
}
func (*service) IdentifyAdmissibleOutputs(context.Context, *transaction.Beef, *chainhash.Hash, []uint32) (overlay.AdmittanceInstructions, error) {
	return overlay.AdmittanceInstructions{}, errors.New("read-only")
}
func (*service) GetDocumentation() string { return "Namespace offline test" }
func (*service) GetMetaData() *overlay.MetaData {
	return &overlay.MetaData{Name: "namespace", Description: "Offline test"}
}
func (*service) AdmissionMode() bm.AdmissionMode                 { return bm.AdmitLockingScript }
func (*service) SpendNotificationMode() bm.SpendNotificationMode { return bm.SpendNone }
func (*service) OutputAdmittedByTopic(context.Context, *bm.OutputAdmittedByTopic) error {
	return errors.New("read-only")
}
func (*service) OutputEvicted(context.Context, *transaction.Outpoint) error {
	return errors.New("read-only")
}
func (x *service) Lookup(ctx context.Context, q *lookup.LookupQuestion) (*lookup.LookupAnswer, error) {
	x.Lock()
	defer x.Unlock()
	x.calls++
	var a struct {
		Operation, Name, Kind, Target string
		Height                        int
	}
	if err := json.Unmarshal(q.Query, &a); err != nil {
		return nil, err
	}
	if a.Operation == "lease" {
		return &lookup.LookupAnswer{Type: lookup.AnswerTypeOutputList}, nil
	}
	ans := &lookup.LookupAnswer{Type: lookup.AnswerTypeFreeform}
	h := x.Heads[x.active]
	var child struct {
		Target string
		Height int
		Zone   string `json:"zone_root"`
	}
	if err := json.Unmarshal(h[1], &child); err != nil {
		return nil, err
	}
	if a.Operation != "record" || a.Name != name || a.Kind != "A" || a.Target != child.Target || a.Height != child.Height {
		return ans, nil
	}
	// Scope the Lease outpoint to both full pinned heads, including expiry and target.
	lease := string(h[0]) + "\n" + string(h[1])
	key := [3]string{child.Zone, name, "A"}
	if x.leases[lease] == child.Zone && x.records[key] != nil {
		ans.Result = x.records[key]
		return ans, nil
	}
	path := os.Getenv("NS_OLD_PACKET")
	if x.source == 1 {
		path = os.Getenv("NS_PACKET")
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	proof := raw(data)
	x.reads++
	x.size += len(proof)
	input, err := json.Marshal(map[string]any{"command": "verify_leased_zone", "parent": h[0], "child": h[1], "name": name, "kind": "A", "proof": proof})
	if err != nil {
		return nil, err
	}
	cmd := exec.CommandContext(ctx, filepath.Join(os.Getenv("NS_RESOLVER"), "target/debug/namespace-reference"))
	cmd.Stdin = bytes.NewReader(input)
	out, err := cmd.Output()
	if err != nil {
		var e *exec.ExitError
		if errors.As(err, &e) && bytes.Contains(e.Stderr, []byte("invalid leased Zone record proof")) {
			return ans, nil
		}
		return nil, err
	}
	var r struct {
		Status, Value string
		Authority     raw
	}
	if err = json.Unmarshal(out, &r); err != nil {
		return nil, err
	}
	var authority struct {
		Zone string `json:"zone_root"`
	}
	if err = json.Unmarshal(r.Authority, &authority); err != nil {
		return nil, err
	}
	if r.Status != "record" || authority.Zone != child.Zone {
		return ans, nil
	}
	ans.Result = map[string]any{"value": r.Value, "proof": proof}
	x.leases[lease] = child.Zone
	x.records[key] = ans.Result
	return ans, nil
}
func mount(t *testing.T) (*hosttest.Host, *service) {
	mounted = nil
	h := hosttest.New(t, hosttest.Options{Modules: []string{"namespace"}, Settings: map[string]string{"OVERLAY_TOPICS": "tm_namespace"}, Headers: hosttest.NewHeaders(t, 100, nil)})
	if mounted == nil {
		t.Fatal("namespace module missing")
	}
	return h, mounted
}
func TestNamespace(t *testing.T) {
	dir := os.Getenv("NS_RESOLVER")
	h, s := mount(t)
	if client := os.Getenv("NS_LINUX_CLIENT"); client != "" {
		runHosted(t, h, s, client)
		return
	}
	for _, c := range []struct {
		stage                string
		active, source, size int
	}{
		{"cold", 0, 0, 478}, {"hot", 0, 0, 0}, {"old-question", 1, 0, 0}, {"stale", 1, 0, 478}, {"refresh", 1, 1, 532}, {"warm", 1, 1, 0}, {"lease", 1, 1, 0},
	} {
		s.Lock()
		s.active = c.active
		s.source = c.source
		s.reads = 0
		s.size = 0
		s.Unlock()
		cmd := exec.Command("node", filepath.Join(dir, "tools/lightweb-client.mjs"), h.URL(), c.stage)
		out, e := cmd.CombinedOutput()
		if e != nil {
			t.Fatalf("%s %v %s", c.stage, e, out)
		}
		s.Lock()
		reads, size := s.reads, s.size
		s.Unlock()
		t.Logf("%s reads=%d bytes=%d %s", c.stage, reads, size, out)
		if size != c.size {
			t.Fatal("unexpected source bytes")
		}
	}
}

// The pipes only coordinate the local test clock. All data goes over /lookup.
func runHosted(t *testing.T, h *hosttest.Host, s *service, client string) {
	t.Helper()
	cmd := exec.Command(client)
	cmd.Env = append(os.Environ(), "NS_LOOPBACK="+h.URL())
	other, b := mount(t)
	if h.URL() == other.URL() || s == b {
		t.Fatal("shared host or service")
	}
	if _, ok := bm.ReplayOnly("tm_namespace"); ok {
		t.Fatal("review changed replay policy")
	}
	cmd.Env = append(cmd.Env, "NS_SECOND="+other.URL())
	cmd.Stderr = os.Stderr
	in, err := cmd.StdinPipe()
	if err != nil {
		t.Fatal(err)
	}
	out, err := cmd.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	defer in.Close()
	lines := bufio.NewScanner(out)
	type counts struct{ calls, bytes int }
	for _, c := range []struct {
		stage      string
		av, as, bv int
		a, b       counts
	}{
		{"cold", 0, 0, 0, counts{1, 478}, counts{}},
		{"hot", 0, 0, 0, counts{}, counts{}},
		{"stale", 1, 0, 0, counts{1, 478}, counts{}},
		{"replay", 1, 0, 0, counts{}, counts{}},
		{"refresh", 1, 0, 1, counts{1, 478}, counts{1, 532}},
		{"warm", 1, 0, 1, counts{}, counts{}},
		{"recover", 1, 1, 1, counts{1, 532}, counts{}},
		{"compare", 1, 1, 1, counts{}, counts{1, 0}},
		{"lease", 1, 1, 1, counts{1, 0}, counts{}},
	} {
		reset := func(x *service, v, source int) {
			x.Lock()
			defer x.Unlock()
			x.active, x.source, x.calls, x.size, x.reads = v, source, 0, 0, 0
		}
		reset(s, c.av, c.as)
		reset(b, c.bv, c.bv)
		start := time.Now()
		if _, err := fmt.Fprintln(in, c.stage); err != nil {
			t.Fatal(err)
		}
		if !lines.Scan() {
			t.Fatalf("%s missing result: %v", c.stage, lines.Err())
		}
		elapsed := time.Since(start)
		check := func(x *service, want counts) {
			x.Lock()
			defer x.Unlock()
			if (counts{x.calls, x.size}) != want || x.reads > 1 || (x.reads == 0) != (x.size == 0) {
				t.Fatalf("%s calls=%d size=%d reads=%d want=%v", c.stage, x.calls, x.size, x.reads, want)
			}
		}
		check(s, c.a)
		check(b, c.b)
		t.Logf("%s A(http,bytes)=%v B(http,bytes)=%v elapsed=%s", lines.Text(), c.a, c.b, elapsed)
	}
	if err := cmd.Wait(); err != nil {
		t.Fatal(err)
	}
}
