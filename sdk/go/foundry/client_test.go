package foundry

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"slices"
	"testing"
	"time"
)

type testCase struct {
	Profile          string         `json:"profile"`
	Approvals        map[string]any `json:"approvals"`
	Evidence         map[string]any `json:"evidence"`
	IssueIntent      map[string]any `json:"issue_intent"`
	BurnIntent       map[string]any `json:"burn_intent"`
	IssuedOutput     AcceptedOutput `json:"issued_output"`
	ChangeOutput     AcceptedOutput `json:"change_output"`
	IssueTransaction string         `json:"issue_transaction"`
	BurnTransaction  string         `json:"burn_transaction"`
	BuildLock        struct {
		Template string            `json:"template"`
		Params   map[string]string `json:"params"`
	} `json:"build_lock_input"`
}

func fixtureClient(t *testing.T) (*Client, testCase) {
	t.Helper()
	root, err := filepath.Abs("../../..")
	if err != nil {
		t.Fatal(err)
	}
	dir := filepath.Join(root, "sdk", "interop", "foundry-app")
	raw, err := os.ReadFile(filepath.Join(dir, "cctp-case.json"))
	if err != nil {
		t.Fatal(err)
	}
	var fixture testCase
	if err := json.Unmarshal(raw, &fixture); err != nil {
		t.Fatal(err)
	}
	python := os.Getenv("FOUNDRY_APP_PYTHON")
	if python == "" {
		python = "python3"
	}
	t.Setenv("PYTHONPATH", filepath.Join(root, "src")+string(os.PathListSeparator)+root)
	t.Setenv("PYTHONDONTWRITEBYTECODE", "1")
	client, err := New(fixture.Profile, CommandTransport(python, filepath.Join(dir, "fixture_host.py")))
	if err != nil {
		t.Fatal(err)
	}
	return client, fixture
}

func requireAPIError(t *testing.T, err error, code string) {
	t.Helper()
	var hostErr *APIError
	if !errors.As(err, &hostErr) || hostErr.Code != code {
		t.Fatalf("expected Foundry %s, got %v", code, err)
	}
}

func requireEffects(t *testing.T, got, want Effects) {
	t.Helper()
	if got.MintedUnits != want.MintedUnits || got.BurnedUnits != want.BurnedUnits ||
		!slices.Equal(got.Outputs, want.Outputs) || !slices.Equal(got.ConsumedOutpoints, want.ConsumedOutpoints) {
		t.Fatalf("effects = %+v, want %+v", got, want)
	}
}

func TestFoundryCCTPFixture(t *testing.T) {
	client, fixture := fixtureClient(t)
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()

	capabilities, err := client.Capabilities(ctx)
	if err != nil {
		t.Fatal(err)
	}
	wantCapabilities := []Capability{
		{BuildLock, Prepare}, {Burn, Assemble}, {Burn, Prepare}, {Issue, Assemble},
		{Issue, Prepare}, {Receive, Validate}, {Recognize, Validate}, {Verify, Validate},
	}
	if !slices.Equal(capabilities.Operations, wantCapabilities) || !capabilities.PrepareReceivedOutput {
		t.Fatalf("unexpected capabilities: %+v", capabilities)
	}

	build, err := client.BuildLock(ctx, fixture.BuildLock.Template, fixture.BuildLock.Params)
	if err != nil {
		t.Fatal(err)
	}
	var lock struct {
		Script string `json:"script_pubkey"`
	}
	if err := json.Unmarshal(build.Original, &lock); err != nil {
		t.Fatal(err)
	}
	if build.Status != "Built" || build.Pin != capabilities.Pin || lock.Script != "6a" {
		t.Fatalf("unexpected lock result: %+v, %q", build, lock.Script)
	}

	issue, err := client.Prepare(ctx, Issue, fixture.IssueIntent)
	if err != nil {
		t.Fatal(err)
	}
	issued, err := client.Assemble(ctx, issue, fixture.Approvals)
	if err != nil {
		t.Fatal(err)
	}
	if issued.Transaction != fixture.IssueTransaction || issued.Preparation.CandidateSHA256 != issue.CandidateSHA256 {
		t.Fatalf("issue transaction or candidate binding changed: %+v", issued)
	}
	requireEffects(t, issued.Effects, Effects{
		MintedUnits: "100", BurnedUnits: "0",
		Outputs: []AssetOutput{{AcceptedOutput: fixture.IssuedOutput, Units: "100"}},
	})

	burn, err := client.Prepare(ctx, Burn, fixture.BurnIntent)
	if err != nil {
		t.Fatal(err)
	}
	mismatch := burn
	mismatch.Candidate = "00"
	_, err = client.Assemble(ctx, mismatch, fixture.Approvals)
	requireAPIError(t, err, "CandidateMismatch")

	burned, err := client.Assemble(ctx, burn, fixture.Approvals)
	if err != nil {
		t.Fatal(err)
	}
	if burned.Transaction != fixture.BurnTransaction || burned.Preparation.Pin != capabilities.Pin {
		t.Fatalf("burn transaction or pin changed: %+v", burned)
	}
	requireEffects(t, burned.Effects, Effects{
		MintedUnits: "0", BurnedUnits: "40", ConsumedOutpoints: []string{fixture.IssuedOutput.Outpoint},
		Outputs: []AssetOutput{{AcceptedOutput: fixture.ChangeOutput, Units: "60"}},
	})

	recognized, err := client.Recognize(ctx, burned.Transaction, 0)
	if err != nil {
		t.Fatal(err)
	}
	var match struct {
		Outpoint string `json:"outpoint"`
	}
	if err = json.Unmarshal(recognized.Original, &match); err != nil {
		t.Fatal(err)
	}
	if recognized.Status != "Match" || match.Outpoint != fixture.ChangeOutput.Outpoint {
		t.Fatalf("unexpected recognized output: %+v, %q", recognized, match.Outpoint)
	}

	units := "60"
	for _, op := range []Operation{Receive, Verify} {
		result, err := client.Validate(ctx, op, fixture.ChangeOutput, fixture.Evidence, &units)
		if err != nil {
			t.Fatal(err)
		}
		if result.Outpoint != fixture.ChangeOutput.Outpoint || result.OutputSHA256 != fixture.ChangeOutput.OutputSHA256 ||
			result.Units == nil || *result.Units != units ||
			result.Provenance != nil || result.Inclusion != nil || result.Spend != nil {
			t.Fatalf("%s returned unexpected receipt: %+v", op, result)
		}
	}

	plan, err := client.PrepareReceivedOutput(ctx, fixture.ChangeOutput)
	if err != nil {
		t.Fatal(err)
	}
	if plan.Kind != "prepare_receipt" || plan.Output != fixture.ChangeOutput ||
		!slices.Equal(plan.InputRefs, []string{"local:" + fixture.ChangeOutput.Outpoint}) {
		t.Fatalf("unexpected change receipt plan: %+v", plan)
	}

	_, err = client.Prepare(ctx, Freeze, nil)
	requireAPIError(t, err, "UnsupportedCapability")
}
