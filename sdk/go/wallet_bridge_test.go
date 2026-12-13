package sdklocal

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestWalletSignerArity(t *testing.T) {
	ctx := context.Background()
	config := Config{Python: os.Getenv("SCRIPT_LAB_SDK_PYTHON"), Bridge: filepath.Join("..", "tests", "arity_bridge.py")}
	for _, mode := range []string{"missing", "0", "1", "2", "3"} {
		t.Run(mode, func(t *testing.T) {
			project := "arity-" + mode
			expected := 1
			if mode == "2" {
				expected = 2
			}
			calls := 0
			check := func(arguments ...[]byte) ([]byte, error) {
				calls++
				if len(arguments) != expected {
					t.Fatalf("signer argument count = %d, want %d", len(arguments), expected)
				}
				for _, arg := range arguments {
					if string(arg) != "\x01" {
						t.Fatalf("unexpected signer argument %x", arg)
					}
				}
				return []byte{2}, nil
			}
			cases := []func() (string, error){
				func() (string, error) { return New(project, config).SignSpend(ctx, Spend{}, check) },
				func() (string, error) {
					return NewWallet(project, config, "").SignInput(ctx, WalletInput{}, func(r SigningRequest) ([]byte, error) {
						if r.UserID != nil {
							return check(r.Payload, r.UserID)
						}
						return check(r.Payload)
					})
				},
			}
			for _, send := range cases {
				result, err := send()
				if mode == "1" || mode == "2" {
					if err != nil || result != "03" {
						t.Fatalf("result=%q err=%v", result, err)
					}
				} else if err == nil || !strings.Contains(err.Error(), "invalid signing request arguments") {
					t.Fatalf("malformed signer reply was not rejected: %v", err)
				}
			}
			if (mode == "1" || mode == "2") && calls != 2 || (mode != "1" && mode != "2") && calls != 0 {
				t.Fatalf("unexpected signer calls: %d", calls)
			}
		})
	}
}
