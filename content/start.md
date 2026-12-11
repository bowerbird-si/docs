+++
title = "Get started"
description = "Install Bowerbird packages for Laravel for Rust or Laravel for Go, wire them into an application and find each package's guide and cookbook."
+++

Every package on this site is a standalone library with an optional or built-in adapter for [Laravel for Rust](https://github.com/laravel/rust-framework) or [Laravel for Go](https://github.com/laravel/go-framework). Ports are tested against fixtures recorded from the original PHP packages, and each package keeps its full documentation and cookbook next to its code.

Choose your ecosystem below to install your first package, then open that package's guide and cookbook for worked recipes.

## Laravel for Rust

Rust packages are published to crates.io. Most ports ship as two crates:

- **`laravel-rust-<name>`**: the Laravel for Rust adapter with validation rules, service providers, route helpers and optional MiniJinja template integration.
- **`laravel-rust-<name>-core`**: a framework-free core crate you can use in plain Rust services, CLIs or background workers without pulling in Laravel.

### 1. Add a crate

Install the adapter crate with `cargo add`, which picks the latest release. Each package's page shows the `laravel-rust` versions it supports and its minimum Rust version:

```sh
cargo add laravel-rust-ogm
```

Or add the core crate directly when you do not need framework wiring:

```sh
cargo add laravel-rust-iban-core
```

### 2. Wire providers or validation rules

Laravel for Rust does not auto-discover packages from `Cargo.toml`. Depending on the package, you either:

- **Attach typed rules directly** on a `#[laravel::input]` struct (packages such as [Phone numbers](/phone/), [Credit card validation](/credit-card/), [IBAN](/iban/) and [OGM](/ogm/) need no provider), or
- **Register a service provider** in `Application::configure().with_providers(...)` (packages such as [Blade templates](/oxblade/), [Oxblade AdminLTE](/oxblade-adminlte/), [Captcha](/captcha/), [QR codes](/qrcode/), [Gravatar](/gravatar/) and [MCP OAuth](/mcp-oauth/)).

```rust
use laravel::Application;
use laravel_rust_qrcode::QrCodeServiceProvider;

let _app = Application::configure()
    .with_providers(|providers| {
        providers.add(QrCodeServiceProvider);
    });
```

### 3. Next steps in Rust

- Build a Blade UI with [Blade templates](/oxblade/), [Oxblade AdminLTE](/oxblade-adminlte/), [Oxblade Icons](/oxblade-icons/) and [Oxblade Icon Sets](/oxblade-icon-sets/).
- Validate forms and payments with [Phone numbers](/phone/), [Credit card validation](/credit-card/), [IBAN](/iban/), [OGM](/ogm/), [Captcha](/captcha/) and [Formatting](/format/).
- Generate codes and assets with [QR codes](/qrcode/), [Barcode generation](/barcode/) and [Gravatar](/gravatar/), or add assistant sign-in with [MCP OAuth](/mcp-oauth/).
- Open any package's **Cookbook** page for compiled, tested recipes using that crate.

## Laravel for Go

Go packages live under `github.com/bowerbird-si/laravel-go-<name>`. Each package's page shows the `go.laravel.com` versions it supports and its minimum Go version. Each module separates its standard-library root package from its Laravel adapter subpackage (such as `laravelqr`, `laraveliban`, `laravelturnstile`, `ogmrule` or `validation`).

### 1. Add a module

Add the latest release with `go get`:

```sh
go get github.com/bowerbird-si/laravel-go-ogm@latest
```

### 2. Register packages or attach validation rules

Laravel for Go wires packages explicitly through `laravel.Options.Packages` instead of scanning `vendor`:

- **Attach typed rules directly** with `validation.For` and `rule.Field` (packages such as [Phone numbers](/go-phone/), [Credit card validation](/go-credit-card/), [IBAN validation](/go-iban/) and [OGM](/go-ogm/) work without a package hook).
- **Install a package** in `laravel.Options.Packages` when it registers routes, template functions or middleware (packages such as [Captcha](/go-captcha/), [Cloudflare Turnstile](/go-turnstile/), [QR codes](/go-qrcode/) and [Barcodes](/go-barcode/)).

```go
package main

import (
	"github.com/bowerbird-si/laravel-go-qrcode/laravelqr"
	laravel "go.laravel.com"
)

func main() {
	_ = laravel.Options{
		Packages: []laravel.Package{laravelqr.Package{}},
	}
}
```

### 3. Next steps in Go

- Protect public forms with [Captcha](/go-captcha/) or [Cloudflare Turnstile](/go-turnstile/), and validate or format input with [Phone numbers](/go-phone/), [Credit card validation](/go-credit-card/), [IBAN validation](/go-iban/), [OGM](/go-ogm/) and [Formatting](/go-format/).
- Render vector and raster codes with [QR codes](/go-qrcode/) and [Barcodes](/go-barcode/).
- Open any package's **Cookbook** page for tested Go recipes using that module.

## How these packages are verified

Every package page shows the exact commit its docs come from, its framework range, and its PHP parity fixture count where it ports a PHP library. Read [Testing against PHP](/testing-against-php/) and [Versioning and support](/versioning/) for the guarantees behind each release.
