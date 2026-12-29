// Package foundry provides the Foundry application API independent of its backend.
package foundry

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os/exec"
)

const Version = "foundry.app/1"

type Operation string
type Phase string

const (
	BuildLock Operation = "build_lock"
	Recognize Operation = "recognize"
	Issue     Operation = "issue"
	Transfer  Operation = "transfer"
	Receive   Operation = "receive"
	Verify    Operation = "verify"
	Burn      Operation = "burn"
	Freeze    Operation = "freeze"
	Unfreeze  Operation = "unfreeze"
	Seize     Operation = "seize"
)

const (
	Prepare  Phase = "prepare"
	Assemble Phase = "assemble"
	Validate Phase = "validate"
)

type Pin struct {
	Protocol        string `json:"protocol"`
	ProfileSHA256   string `json:"profile_sha256"`
	ArtifactSHA256  string `json:"artifact_sha256"`
	ProjectABI      string `json:"project_abi"`
	ContractVersion int    `json:"contract_version"`
}

type Capability struct {
	Operation Operation `json:"operation"`
	Phase     Phase     `json:"phase"`
}

type Capabilities struct {
	Pin                   Pin          `json:"pin"`
	Operations            []Capability `json:"operations"`
	PrepareReceivedOutput bool         `json:"prepare_received_output"`
}

type TemplateResult struct {
	Operation Operation       `json:"operation"`
	Pin       Pin             `json:"pin"`
	Status    string          `json:"status"`
	Original  json.RawMessage `json:"original"`
}

type Prepared struct {
	Operation       Operation       `json:"operation"`
	Pin             Pin             `json:"pin"`
	Candidate       string          `json:"candidate"`
	CandidateSHA256 string          `json:"candidate_sha256"`
	Original        json.RawMessage `json:"original"`
}

type Assembled struct {
	Preparation Prepared        `json:"preparation"`
	Transaction string          `json:"transaction"`
	Effects     Effects         `json:"effects"`
	Original    json.RawMessage `json:"original"`
}

type AcceptedOutput struct {
	Outpoint      string `json:"outpoint"`
	OutputSHA256  string `json:"output_sha256"`
	ProfileSHA256 string `json:"profile_sha256"`
}

type AssetOutput struct {
	AcceptedOutput
	Units string `json:"units"`
}

type Effects struct {
	ConsumedOutpoints []string      `json:"consumed_outpoints"`
	MintedUnits       string        `json:"minted_units"`
	BurnedUnits       string        `json:"burned_units"`
	Outputs           []AssetOutput `json:"outputs"`
}

type Inclusion struct {
	Evidence      string `json:"evidence"`
	Confirmations *int   `json:"confirmations"`
}

type TipSpend struct {
	Status     string `json:"status"`
	TipHash    string `json:"tip_hash"`
	Source     string `json:"source"`
	EvidenceID string `json:"evidence_id"`
}

type Receipt struct {
	Outpoint     string     `json:"outpoint"`
	OutputSHA256 string     `json:"output_sha256"`
	Units        *string    `json:"units"`
	Provenance   *string    `json:"provenance"`
	Inclusion    *Inclusion `json:"inclusion"`
	Spend        *TipSpend  `json:"spend"`
}

type ReceiptPlan struct {
	Kind       string         `json:"kind"`
	Output     AcceptedOutput `json:"output"`
	ReceiptRef string         `json:"receipt_ref,omitempty"`
	InputRefs  []string       `json:"input_refs,omitempty"`
}

type APIError struct {
	Code    string `json:"code"`
	Message string `json:"message"`
}

func (e *APIError) Error() string { return e.Code + ": " + e.Message }

// Transport exchanges one JSON request and response. It must respect ctx.
type Transport func(ctx context.Context, request []byte) ([]byte, error)

type Client struct {
	profile   string
	transport Transport
}

func New(profile string, transport Transport) (*Client, error) {
	if profile == "" || transport == nil {
		return nil, errors.New("foundry: profile and transport are required")
	}
	return &Client{profile: profile, transport: transport}, nil
}

// CommandTransport invokes a local host directly and exchanges JSON over stdin and stdout.
func CommandTransport(executable string, args ...string) Transport {
	argv := append([]string(nil), args...)
	return func(ctx context.Context, request []byte) ([]byte, error) {
		cmd := exec.CommandContext(ctx, executable, argv...)
		cmd.Stdin = bytes.NewReader(request)
		out, err := cmd.Output()
		if err != nil {
			return nil, fmt.Errorf("foundry host: %w", err)
		}
		return out, nil
	}
}

type request struct {
	Version string         `json:"version"`
	Profile string         `json:"profile"`
	Method  string         `json:"method"`
	Input   map[string]any `json:"input"`
}

type response struct {
	Version string          `json:"version"`
	OK      *bool           `json:"ok"`
	Result  json.RawMessage `json:"result"`
	Error   *APIError       `json:"error"`
}

func call[T any](ctx context.Context, client *Client, method string, input map[string]any) (T, error) {
	var result T
	if client == nil || client.transport == nil {
		return result, errors.New("foundry: invalid client")
	}
	data, err := json.Marshal(request{Version, client.profile, method, input})
	if err != nil {
		return result, fmt.Errorf("foundry request: %w", err)
	}
	raw, err := client.transport(ctx, data)
	if err != nil {
		return result, err
	}
	var reply response
	if err := json.Unmarshal(raw, &reply); err != nil {
		return result, fmt.Errorf("foundry response: %w", err)
	}
	if reply.Version != Version || reply.OK == nil {
		return result, errors.New("foundry: invalid response envelope")
	}
	if !*reply.OK {
		if reply.Error == nil || reply.Error.Code == "" || len(reply.Result) != 0 {
			return result, errors.New("foundry: invalid error response")
		}
		return result, reply.Error
	}
	rawResult := bytes.TrimSpace(reply.Result)
	if reply.Error != nil || len(rawResult) < 2 || rawResult[0] != '{' {
		return result, errors.New("foundry: invalid result response")
	}
	if err := json.Unmarshal(rawResult, &result); err != nil {
		return result, fmt.Errorf("foundry result: %w", err)
	}
	return result, nil
}

func object[T any](fields map[string]T) map[string]T {
	if fields == nil {
		return map[string]T{}
	}
	return fields
}

func (c *Client) Capabilities(ctx context.Context) (Capabilities, error) {
	return call[Capabilities](ctx, c, "capabilities", map[string]any{})
}

func (c *Client) BuildLock(ctx context.Context, template string, params map[string]string) (TemplateResult, error) {
	return call[TemplateResult](ctx, c, "build_lock", map[string]any{"template": template, "params": object(params)})
}

func (c *Client) Recognize(ctx context.Context, transaction string, vout uint32) (TemplateResult, error) {
	return call[TemplateResult](ctx, c, "recognize", map[string]any{"transaction": transaction, "vout": vout})
}

func (c *Client) Prepare(ctx context.Context, operation Operation, intent map[string]any) (Prepared, error) {
	return call[Prepared](ctx, c, "prepare", map[string]any{"operation": operation, "intent": object(intent)})
}

func (c *Client) Assemble(ctx context.Context, prepared Prepared, approvals map[string]any) (Assembled, error) {
	return call[Assembled](ctx, c, "assemble", map[string]any{"prepared": prepared, "approvals": object(approvals)})
}

func (c *Client) Validate(ctx context.Context, operation Operation, output AcceptedOutput, evidence map[string]any, expectedUnits *string) (Receipt, error) {
	input := map[string]any{"operation": operation, "output": output, "evidence": object(evidence)}
	if expectedUnits != nil {
		input["expected_units"] = *expectedUnits
	}
	return call[Receipt](ctx, c, "validate", input)
}

func (c *Client) PrepareReceivedOutput(ctx context.Context, output AcceptedOutput) (ReceiptPlan, error) {
	return call[ReceiptPlan](ctx, c, "prepare_received_output", map[string]any{"output": output})
}
