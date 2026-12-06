+++
title = "Belgian invoice with OGM, IBAN and EPC QR code"
description = "Generate a deterministic Belgian OGM reference, validate a SEPA beneficiary IBAN and serve an EPC069-12 payment QR code in Laravel for Rust."
[extra]
ecosystem = "laravel-rust"
twin = "belgian-invoice-go"
[extra.tested_with]
iban = "0.1.0"
ogm = "0.1.0"
qrcode = "0.1.0"
+++

Belgian invoices normally print three pieces of payment data together: a formatted IBAN, a structured `+++XXX/XXXX/XXXXX+++` OGM/VCS reference derived from the invoice number, and a scannable EPC069-12 ("SEPA credit transfer") QR code that banking apps pre-fill. This recipe wires `laravel-rust-iban`, `laravel-rust-ogm` and `laravel-rust-qrcode` into one domain module and a Laravel route.

## Dependencies

```toml
[dependencies]
laravel = { package = "laravel-rust", version = "0.2.0" }
laravel-rust-iban = "0.1"
laravel-rust-ogm = "0.1"
laravel-rust-qrcode = "0.1"
```

## Build the creditor, payment block and QR route

Validate the creditor IBAN once at startup (`Iban::parse` plus `country().is_sepa()`), derive a deterministic 10-digit OGM base from each invoice number with `Ogm::from_base`, and render an ISO 8859-1 / Error Correction M QR code matching EPC069-12:

```rust
use std::fmt;

use laravel::container::Inject;
use laravel::http::Response;
use laravel::routing::Params;
use laravel_rust_iban::Iban;
use laravel_rust_ogm::{Ogm, OgmError};
use laravel_rust_qrcode::{
    Encoding, ErrorCorrection, Format, Generator, RenderedCode, image_response,
};

/// Who gets paid. Build it once, from configuration.
#[derive(Clone, Debug)]
pub struct Creditor {
    name: String,
    iban: Iban,
}

/// The payment block printed on one invoice.
#[derive(Clone, Debug)]
pub struct Payment {
    creditor: Creditor,
    reference: Ogm,
    amount_cents: u64,
}

#[derive(Debug)]
pub enum PaymentError {
    Iban(laravel_rust_iban::Error),
    NotSepa(String),
    InvoiceNumber(OgmError),
    Amount(u64),
    Qr(laravel_rust_qrcode::Error),
}

impl fmt::Display for PaymentError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Iban(error) => write!(f, "creditor IBAN: {error}"),
            Self::NotSepa(country) => {
                write!(f, "creditor IBAN: {country} is not in the SEPA zone")
            }
            Self::InvoiceNumber(error) => write!(f, "invoice number: {error}"),
            Self::Amount(cents) => {
                write!(f, "amount: {cents} cents is outside 0.01 to 999999999.99")
            }
            Self::Qr(error) => write!(f, "QR code: {error}"),
        }
    }
}

impl std::error::Error for PaymentError {}

impl Creditor {
    /// Parses the IBAN as people paste it (spaces, lower case) and keeps SEPA accounts only.
    pub fn new(name: &str, iban: &str) -> Result<Self, PaymentError> {
        let iban = Iban::parse(iban).map_err(PaymentError::Iban)?;
        if !iban.country().is_sepa() {
            return Err(PaymentError::NotSepa(iban.country_code().to_owned()));
        }
        // The payment QR code allows 70 characters for the name.
        let name = name.trim().chars().take(70).collect();
        Ok(Self { name, iban })
    }

    /// The payment for invoice `number`. Padded to 10 digits, it becomes the OGM base,
    /// so the reference stays identical every time the invoice is printed.
    pub fn payment(&self, number: u64, amount_cents: u64) -> Result<Payment, PaymentError> {
        let reference =
            Ogm::from_base(&format!("{number:010}")).map_err(PaymentError::InvoiceNumber)?;
        if !(1..=99_999_999_999).contains(&amount_cents) {
            return Err(PaymentError::Amount(amount_cents));
        }
        Ok(Payment {
            creditor: self.clone(),
            reference,
            amount_cents,
        })
    }
}

impl Payment {
    /// `+++XXX/XXXX/XXXXX+++`, the form printed on Belgian invoices.
    pub fn reference(&self) -> String {
        self.reference.to_plus_format()
    }

    /// The IBAN in groups of four, for print.
    pub fn iban(&self) -> String {
        self.creditor.iban.human_format()
    }

    /// The amount as `1234.50`.
    pub fn amount(&self) -> String {
        format!("{}.{:02}", self.amount_cents / 100, self.amount_cents % 100)
    }

    /// The EPC069-12 ("SEPA credit transfer") payload that banking apps read from the QR code.
    pub fn epc_payload(&self) -> String {
        [
            "BCD",                                // service tag
            "002",                                // version: BIC is optional
            "2",                                  // character set: ISO 8859-1
            "SCT",                                // SEPA credit transfer
            "",                                   // BIC
            &self.creditor.name,
            self.creditor.iban.machine_format(),
            &format!("EUR{}", self.amount()),
            "",                                   // purpose code
            "",                                   // structured creditor reference (ISO 11649)
            &self.reference(),                    // remittance text
        ]
        .join("\n")
    }

    /// The payment QR code. EPC069-12 asks for error correction level M.
    pub fn qr_code(&self, format: Format) -> Result<RenderedCode, PaymentError> {
        Generator::new()
            .format(format)
            .size(240)
            .margin(2)
            .encoding(Encoding::Latin1)
            .error_correction(ErrorCorrection::Medium)
            .generate(&self.epc_payload())
            .map_err(PaymentError::Qr)
    }
}

/// Looks up an invoice's amount in cents. Your app reads it from the database.
pub trait Invoices: Send + Sync + 'static {
    fn amount_cents(&self, number: u64) -> Option<u64>;
}

/// `GET /invoices/{number}/payment.svg`
pub async fn payment_qr(
    Params(number): Params<u64>,
    creditor: Inject<Creditor>,
    invoices: Inject<dyn Invoices>,
) -> laravel::Result<Response> {
    let amount = invoices
        .amount_cents(number)
        .ok_or_else(|| laravel::abort(404))?;
    let code = creditor
        .payment(number, amount)
        .and_then(|payment| payment.qr_code(Format::Svg))
        .map_err(|error| laravel::abort_with(500, error.to_string()))?;
    Ok(image_response(code))
}
```

## Verify the payload, error paths and HTTP route

```rust
use std::sync::Arc;

use laravel::Application;
use laravel::testing::prelude::*;
use laravel_rust_qrcode::Format;

// BE68 5390 0754 7034 is the documented example IBAN for Belgium, not a real account.
fn creditor() -> Creditor {
    Creditor::new("Example Supplies BV", "be68 5390 0754 7034").unwrap()
}

#[test]
fn the_payment_block_has_a_reference_an_iban_and_a_qr_payload() {
    let payment = creditor().payment(2_026_000_042, 12_350).unwrap();

    assert_eq!(payment.reference(), "+++202/6000/04236+++");
    assert_eq!(payment.iban(), "BE68 5390 0754 7034");
    assert_eq!(payment.amount(), "123.50");
    assert_eq!(
        payment.epc_payload(),
        "BCD\n002\n2\nSCT\n\nExample Supplies BV\nBE68539007547034\nEUR123.50\n\n\n+++202/6000/04236+++"
    );

    let svg = payment.qr_code(Format::Svg).unwrap();
    assert_eq!(svg.content_type(), "image/svg+xml");
}

#[test]
fn it_refuses_bad_input() {
    assert!(matches!(
        Creditor::new("Example", "BE68 5390 0754 7035"),
        Err(PaymentError::Iban(_))
    ));
    // TR33 0006 1005 1978 6457 8413 26 is the documented example IBAN for Türkiye, outside SEPA.
    assert!(matches!(
        Creditor::new("Example", "TR33 0006 1005 1978 6457 8413 26"),
        Err(PaymentError::NotSepa(country)) if country == "TR"
    ));
    assert!(matches!(
        creditor().payment(12_345_678_901, 100),
        Err(PaymentError::InvoiceNumber(_))
    ));
    assert!(matches!(
        creditor().payment(42, 0),
        Err(PaymentError::Amount(0))
    ));
}

struct OneInvoice;

impl Invoices for OneInvoice {
    fn amount_cents(&self, number: u64) -> Option<u64> {
        (number == 2_026_000_042).then_some(12_350)
    }
}

#[tokio::test]
async fn the_route_serves_the_qr_code() {
    let app = Application::configure()
        .for_testing(env!("CARGO_MANIFEST_DIR"))
        .with_services(|services| {
            services.instance(creditor());
            services.instance_as::<dyn Invoices>(Arc::new(OneInvoice));
        })
        .with_routing(|routes, _| {
            routes.routes(|route| {
                route.get("/invoices/{number}/payment.svg", payment_qr);
            });
        })
        .create();

    app.get("/invoices/2026000042/payment.svg")
        .await
        .assert_ok()
        .assert_header("content-type", "image/svg+xml");
    app.get("/invoices/7/payment.svg").await.assert_status(404);
}
```

## Notes

- Store `reference.digits()` (`"202600004236"`) in a unique column for bank reconciliation and print `reference.to_plus_format()` on the invoice PDF.
- If a creditor name contains characters outside ISO 8859-1, switch line 3 of `epc_payload()` from `"2"` to `"1"` (UTF-8) and pass `Encoding::Utf8` to `Generator`.
- See each package's guide for more detail: [OGM](/ogm/), [IBAN](/iban/) and [QR codes](/qrcode/).
