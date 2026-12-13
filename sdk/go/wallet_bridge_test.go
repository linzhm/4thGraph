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
					return NewWallet(project, config, nil).SignInput(ctx, WalletInput{}, func(r SigningRequest) ([]byte, error) {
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

func TestWalletSelectorPresence(t *testing.T) {
	ctx := context.Background()
	config := Config{Python: os.Getenv("SCRIPT_LAB_SDK_PYTHON"), Bridge: filepath.Join("..", "tests", "selector_bridge.py")}
	const project = "p2pk-p2pkh-baseline"
	empty, zero := "", "0"
	suppliedTemplate := ""
	explicitEmptyTemplate := NewWallet(project, config, &suppliedTemplate)
	suppliedTemplate = "p2pk"
	key := "01"
	owner := "0000000000000000000000000000000000000000"
	wallet := NewWallet(project, config, nil)
	lock, err := wallet.CreateLock(ctx, LockRequest{PublicKey: &key})
	if err != nil || lock != "51" {
		t.Fatalf("omitted template lock=%q err=%v", lock, err)
	}
	deferred := NewWallet("p2pkh-r1-deferred", config, nil)
	zeroLock, err := deferred.CreateLock(ctx, LockRequest{PublicKey: &key, ValueSats: &zero})
	if err != nil || zeroLock != "52" {
		t.Fatalf("explicit zero lock=%q err=%v", zeroLock, err)
	}
	if recognized, err := deferred.Recognize(ctx, RecognizeRequest{Script: zeroLock, PublicKey: &key, ValueSats: &zero}); err != nil || recognized == nil {
		t.Fatalf("explicit zero recognition failed: %v", err)
	}
	if recognized, err := wallet.Recognize(ctx, RecognizeRequest{Script: lock}); err != nil || recognized == nil {
		t.Fatalf("an omitted expected key should allow unscoped recognition: %v", err)
	}
	for _, tc := range []struct {
		name string
		call func() error
	}{
		{"empty expected key", func() error {
			_, err := wallet.Recognize(ctx, RecognizeRequest{Script: lock, PublicKey: &empty})
			return err
		}},
		{"empty amount", func() error {
			_, err := wallet.CreateLock(ctx, LockRequest{PublicKey: &key, ValueSats: &empty})
			return err
		}},
		{"empty template", func() error {
			_, err := explicitEmptyTemplate.CreateLock(ctx, LockRequest{PublicKey: &key})
			return err
		}},
		{"empty key plus valid owner", func() error {
			_, err := wallet.CreateLock(ctx, LockRequest{PublicKey: &empty, OwnerHash160: &owner})
			return err
		}},
		{"empty legacy profile", func() error {
			_, err := New(project, config).Lock(ctx, key, &empty)
			return err
		}},
		{"empty legacy expected key", func() error {
			_, err := New(project, config).Recognize(ctx, lock, &empty)
			return err
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if err := tc.call(); err == nil {
				t.Fatal("explicit empty selector unexpectedly accepted")
			}
		})
	}
}
