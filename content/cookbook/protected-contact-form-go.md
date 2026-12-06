+++
title = "Callback form with Captcha and E.164 phone"
description = "Validate a public callback endpoint with a one-time keyed image captcha and international phone normalization to E.164 in Laravel for Go."
[extra]
ecosystem = "laravel-go"
twin = "protected-contact-form-rust"
[extra.tested_with]
go-captcha = "0.1.0"
go-phone = "0.1.0"
+++

A public "Request a callback" endpoint faces two immediate hazards: automated spam submissions and phone numbers entered in local formats that cannot be dialed consistently. This recipe combines `laravel-go-captcha` and `laravel-go-phone` to verify a one-time keyed challenge and normalize every accepted number to E.164.

## Install

```sh
go get github.com/bowerbird-si/laravel-go-captcha@v0.1.0 \
       github.com/bowerbird-si/laravel-go-phone@v0.1.0
```

## Validate input and normalize to E.164

`phonevalidation.Rule()` automatically reads the sibling `phone_country` field when parsing national input, while `captcha.Keyed()` checks `captcha` against `captcha_key` and consumes the challenge on first use:

```go
package contact

import (
	"net/http"

	captcha "github.com/bowerbird-si/laravel-go-captcha"
	"github.com/bowerbird-si/laravel-go-phone"
	phonevalidation "github.com/bowerbird-si/laravel-go-phone/validation"
	"go.laravel.com/validation"
	"go.laravel.com/validation/rule"
	"go.laravel.com/web"
)

// CallbackRequest is the JSON payload submitted to POST /api/callback.
type CallbackRequest struct {
	Name         string `json:"name"`
	Phone        string `json:"phone"`
	PhoneCountry string `json:"phone_country"`
	Captcha      string `json:"captcha"`
	CaptchaKey   string `json:"captcha_key"`
}

// Rules validates the phone number (reading the companion phone_country field) and checks
// the one-time keyed captcha answer.
func (f *CallbackRequest) Rules() validation.Rules {
	return validation.For(f,
		rule.Field(&f.Name, rule.Required),
		rule.Field(&f.Phone, rule.Required, phonevalidation.Rule()),
		rule.Field(&f.Captcha, rule.Required, captcha.Keyed()),
	)
}

// Callback is the normalized callback returned after validation.
type Callback struct {
	Name    string `json:"name"`
	Phone   string `json:"phone"`
	Display string `json:"display"`
}

// Store handles POST /api/callback.
func Store(r *web.Request) *web.Response {
	input, err := r.Validate[CallbackRequest]()
	if err != nil {
		return web.Fail(err)
	}
	var countries []string
	if input.PhoneCountry != "" {
		countries = []string{input.PhoneCountry}
	}
	number, err := phone.Parse(input.Phone, countries...)
	if err != nil {
		return web.Abort(http.StatusUnprocessableEntity)
	}
	e164, err := number.E164()
	if err != nil {
		return web.Abort(http.StatusUnprocessableEntity)
	}
	display, err := number.International()
	if err != nil {
		return web.Abort(http.StatusUnprocessableEntity)
	}
	return web.JSON(Callback{
		Name:    input.Name,
		Phone:   e164,
		Display: display,
	}).WithStatus(http.StatusCreated)
}
```

## Wire the package and test validation, normalization and replay

Install `captcha.New(...)` in `laravel.Options.Packages` (setting `SingleProcess = true` for the in-memory cache used in tests) and attach `captchatest.Record` to read generated answers without bypassing verification:

```go
package contact_test

import (
	"encoding/json"
	"net/http"
	"testing"

	captcha "github.com/bowerbird-si/laravel-go-captcha"
	"github.com/bowerbird-si/laravel-go-captcha/captchatest"
	laravel "go.laravel.com"
	"go.laravel.com/config"
	"go.laravel.com/laraveltest"
	"go.laravel.com/routing"
)

func setupApp(t *testing.T) (*laraveltest.Client, *captchatest.Recorder) {
	t.Helper()
	pkg := captcha.New(func(cfg *captcha.Config) {
		cfg.SingleProcess = true
	})
	rec := captchatest.Record(pkg)
	client := laraveltest.New(t, laravel.Options{
		Packages: []laravel.Package{pkg},
		Routes: laravel.Routes{API: func(route *routing.Router, _ *config.Config) {
			route.Post("/callback", Store)
		}},
	})
	return client, rec
}

func issueKey(t *testing.T, client *laraveltest.Client, rec *captchatest.Recorder) (string, string) {
	t.Helper()
	res := client.Get("/captcha/api/default").AssertOK()
	var body struct {
		Key string `json:"key"`
	}
	if err := json.Unmarshal([]byte(res.Body), &body); err != nil {
		t.Fatal(err)
	}
	return body.Key, rec.AnswerFor(t, body.Key)
}

// 555-0100 to 555-0199 are reserved for fiction in North America.
func TestValidRequestNormalizesToE164(t *testing.T) {
	client, rec := setupApp(t)
	key, answer := issueKey(t, client, rec)

	res := client.PostJSON("/api/callback", map[string]string{
		"name":          "North Desk",
		"phone":         "(202) 555-0123",
		"phone_country": "US",
		"captcha":       answer,
		"captcha_key":   key,
	}).AssertStatus(http.StatusCreated)

	var got Callback
	if err := json.Unmarshal([]byte(res.Body), &got); err != nil {
		t.Fatal(err)
	}
	if got.Phone != "+12025550123" || got.Display != "+1 202-555-0123" {
		t.Fatalf("got %+v", got)
	}
}

func TestWrongCaptchaOrBadPhoneIsRefused(t *testing.T) {
	client, rec := setupApp(t)

	key, _ := issueKey(t, client, rec)
	client.PostJSON("/api/callback", map[string]string{
		"name":        "North Desk",
		"phone":       "+12025550123",
		"captcha":     "wrong",
		"captcha_key": key,
	}).AssertStatus(http.StatusUnprocessableEntity).AssertInvalid("captcha")

	key, answer := issueKey(t, client, rec)
	client.PostJSON("/api/callback", map[string]string{
		"name":          "North Desk",
		"phone":         "12",
		"phone_country": "US",
		"captcha":       answer,
		"captcha_key":   key,
	}).AssertStatus(http.StatusUnprocessableEntity).AssertInvalid("phone")
}

func TestCaptchaAnswerWorksOnce(t *testing.T) {
	client, rec := setupApp(t)
	key, answer := issueKey(t, client, rec)
	body := map[string]string{
		"name":        "North Desk",
		"phone":       "+12025550123",
		"captcha":     answer,
		"captcha_key": key,
	}

	client.PostJSON("/api/callback", body).AssertStatus(http.StatusCreated)
	client.PostJSON("/api/callback", body).AssertStatus(http.StatusUnprocessableEntity)
}
```

## Notes

- In production, configure Redis or a shared database cache store for `laravel-go-captcha` instead of `SingleProcess = true`.
- See each package's guide for rate limits, profiles and phone country options: [Captcha](/go-captcha/) and [Phone numbers](/go-phone/).
