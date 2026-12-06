+++
title = "Belgian invoice with OGM, IBAN and EPC QR code"
description = "Generate a deterministic Belgian OGM reference, validate a SEPA beneficiary IBAN and serve an EPC069-12 payment QR code in Laravel for Go."
[extra]
ecosystem = "laravel-go"
twin = "belgian-invoice-rust"
[extra.tested_with]
go-iban = "0.1.0"
go-ogm = "0.1.0"
go-qrcode = "0.1.0"
+++

Belgian invoices normally print three pieces of payment data together: a formatted IBAN, a structured `+++XXX/XXXX/XXXXX+++` OGM/VCS reference derived from the invoice number, and a scannable EPC069-12 ("SEPA credit transfer") QR code that banking apps pre-fill. This recipe wires `laravel-go-iban`, `laravel-go-ogm` and `laravel-go-qrcode` into one Go package and a Laravel for Go route.

## Install

```sh
go get github.com/bowerbird-si/laravel-go-iban@v0.1.0 \
       github.com/bowerbird-si/laravel-go-ogm@v0.1.0 \
       github.com/bowerbird-si/laravel-go-qrcode@v0.1.0
```

## Build the creditor, payment block and QR route

Validate the creditor IBAN once at startup (`iban.Parse` plus `Country().SEPA()`), derive a deterministic 10-digit OGM base from each invoice number with `ogm.FromBase`, and render an ISO 8859-1 / Error Correction M QR code through `laravelqr.Response`:

```go
package invoice

import (
	"errors"
	"fmt"
	"net/http"
	"strconv"
	"strings"

	"github.com/bowerbird-si/laravel-go-iban"
	"github.com/bowerbird-si/laravel-go-ogm"
	"github.com/bowerbird-si/laravel-go-qrcode"
	"github.com/bowerbird-si/laravel-go-qrcode/laravelqr"
	"go.laravel.com/web"
)

var (
	ErrNotSEPA = errors.New("invoice: the creditor IBAN is outside the SEPA zone")
	ErrAmount  = errors.New("invoice: the amount must be between 0.01 and 999999999.99")
)

// Creditor is who gets paid. Build it once, from configuration.
type Creditor struct {
	Name string
	IBAN iban.IBAN
}

// NewCreditor parses the IBAN as people paste it (spaces, lower case) and keeps SEPA accounts only.
func NewCreditor(name, account string) (Creditor, error) {
	parsed, err := iban.Parse(account)
	if err != nil {
		return Creditor{}, fmt.Errorf("invoice: creditor IBAN: %w", err)
	}
	if !parsed.Country().SEPA() {
		return Creditor{}, ErrNotSEPA
	}
	// The payment QR code allows 70 characters for the name.
	name = strings.TrimSpace(name)
	if runes := []rune(name); len(runes) > 70 {
		name = string(runes[:70])
	}
	return Creditor{Name: name, IBAN: parsed}, nil
}

// Payment is the payment block printed on one invoice.
type Payment struct {
	Creditor    Creditor
	Reference   ogm.OGM
	AmountCents int64
}

// Payment returns the payment for invoice number. Padded to 10 digits, it becomes the OGM base,
// so the reference stays identical every time the invoice is printed.
func (c Creditor) Payment(number, amountCents int64) (Payment, error) {
	reference, err := ogm.FromBase(fmt.Sprintf("%010d", number))
	if err != nil {
		return Payment{}, fmt.Errorf("invoice: invoice number: %w", err)
	}
	if amountCents < 1 || amountCents > 99_999_999_999 {
		return Payment{}, ErrAmount
	}
	return Payment{Creditor: c, Reference: reference, AmountCents: amountCents}, nil
}

// Amount returns the amount as 1234.50.
func (p Payment) Amount() string {
	return fmt.Sprintf("%d.%02d", p.AmountCents/100, p.AmountCents%100)
}

// EPCPayload returns the EPC069-12 ("SEPA credit transfer") text that banking apps read from the QR code.
func (p Payment) EPCPayload() string {
	return strings.Join([]string{
		"BCD",                     // service tag
		"002",                     // version: BIC is optional
		"2",                       // character set: ISO 8859-1
		"SCT",                     // SEPA credit transfer
		"",                        // BIC
		p.Creditor.Name,           // beneficiary
		p.Creditor.IBAN.Machine(), // account
		"EUR" + p.Amount(),        // amount
		"",                        // purpose code
		"",                        // structured creditor reference (ISO 11649)
		p.Reference.String(),      // remittance text: +++XXX/XXXX/XXXXX+++
	}, "\n")
}

// QROptions are the options for the payment QR code. EPC069-12 asks for error correction level M.
var QROptions = []qrcode.Option{
	qrcode.Size(240),
	qrcode.Margin(2),
	qrcode.Encoding("ISO-8859-1"),
	qrcode.ErrorCorrection(qrcode.Medium),
}

// Invoices looks up an invoice's amount in cents. Your app reads it from the database.
type Invoices interface {
	AmountCents(number int64) (int64, bool)
}

// PaymentQR serves GET /invoices/{number}/payment.svg.
func PaymentQR(creditor Creditor, invoices Invoices) web.Handler {
	return func(r *web.Request) *web.Response {
		number, err := strconv.ParseInt(r.PathValue("number"), 10, 64)
		if err != nil {
			return web.Abort(http.StatusNotFound)
		}
		amount, ok := invoices.AmountCents(number)
		if !ok {
			return web.Abort(http.StatusNotFound)
		}
		payment, err := creditor.Payment(number, amount)
		if err != nil {
			return web.Fail(err)
		}
		response, err := laravelqr.Response(r.Context(), payment.EPCPayload(), qrcode.SVGFormat, QROptions...)
		if err != nil {
			return web.Fail(err)
		}
		return response
	}
}
```

## Verify the payload, error paths and HTTP route

```go
package invoice_test

import (
	"errors"
	"testing"

	"github.com/bowerbird-si/laravel-go-qrcode/laravelqr"
	laravel "go.laravel.com"
	"go.laravel.com/config"
	"go.laravel.com/laraveltest"
	"go.laravel.com/routing"
)

// BE68 5390 0754 7034 is the documented example IBAN for Belgium, not a real account.
func creditor(t *testing.T) Creditor {
	t.Helper()
	c, err := NewCreditor("Example Supplies BV", "be68 5390 0754 7034")
	if err != nil {
		t.Fatal(err)
	}
	return c
}

func TestPaymentBlock(t *testing.T) {
	payment, err := creditor(t).Payment(2_026_000_042, 12_350)
	if err != nil {
		t.Fatal(err)
	}

	if got := payment.Reference.String(); got != "+++202/6000/04236+++" {
		t.Errorf("reference = %q", got)
	}
	if got := payment.Creditor.IBAN.Human(); got != "BE68 5390 0754 7034" {
		t.Errorf("IBAN = %q", got)
	}
	want := "BCD\n002\n2\nSCT\n\nExample Supplies BV\nBE68539007547034\nEUR123.50\n\n\n+++202/6000/04236+++"
	if got := payment.EPCPayload(); got != want {
		t.Errorf("payload = %q", got)
	}
}

func TestBadInput(t *testing.T) {
	if _, err := NewCreditor("Example", "BE68 5390 0754 7035"); err == nil {
		t.Error("accepted an IBAN with wrong check digits")
	}
	// TR33 0006 1005 1978 6457 8413 26 is the documented example IBAN for Türkiye, outside SEPA.
	if _, err := NewCreditor("Example", "TR33 0006 1005 1978 6457 8413 26"); !errors.Is(err, ErrNotSEPA) {
		t.Errorf("err = %v, want ErrNotSEPA", err)
	}
	if _, err := creditor(t).Payment(12_345_678_901, 100); err == nil {
		t.Error("accepted an 11-digit invoice number")
	}
	if _, err := creditor(t).Payment(42, 0); !errors.Is(err, ErrAmount) {
		t.Errorf("err = %v, want ErrAmount", err)
	}
}

type oneInvoice struct{}

func (oneInvoice) AmountCents(number int64) (int64, bool) {
	return 12_350, number == 2_026_000_042
}

func TestRoute(t *testing.T) {
	handler := PaymentQR(creditor(t), oneInvoice{})
	client := laraveltest.New(t, laravel.Options{
		Packages: []laravel.Package{laravelqr.Package{}},
		Routes: laravel.Routes{Web: func(route *routing.Router, _ *config.Config) {
			route.Get("/invoices/{number}/payment.svg", handler)
		}},
	})

	client.Get("/invoices/2026000042/payment.svg").
		AssertOK().
		AssertHeader("Content-Type", "image/svg+xml")
	client.Get("/invoices/7/payment.svg").AssertNotFound()
}
```

## Notes

- Store `payment.Reference.Digits()` (`"202600004236"`) in a unique column for bank reconciliation and print `payment.Reference.String()` on the invoice PDF.
- If a creditor name contains characters outside ISO 8859-1, switch line 3 of `EPCPayload()` from `"2"` to `"1"` (UTF-8) and pass `qrcode.Encoding("UTF-8")`.
- See each package's guide for more detail: [OGM](/go-ogm/), [IBAN validation](/go-iban/) and [QR codes](/go-qrcode/).
