+++
title = "Callback form with Captcha and E.164 phone"
description = "Validate a public callback endpoint with a one-time keyed image captcha and international phone normalization to E.164 in Laravel for Rust."
[extra]
ecosystem = "laravel-rust"
twin = "protected-contact-form-go"
[extra.tested_with]
captcha = "0.1.0"
phone = "0.1.0"
+++

A public "Request a callback" endpoint faces two immediate hazards: automated spam submissions and phone numbers entered in local formats that cannot be dialed consistently. This recipe combines `laravel-rust-captcha` and `laravel-rust-phone` to verify a one-time keyed challenge and normalize every accepted number to E.164.

## Dependencies

```toml
[dependencies]
laravel = { package = "laravel-rust", version = "0.2.0" }
laravel-rust-captcha = "0.1"
laravel-rust-phone = "0.1"
serde = { version = "1", features = ["derive"] }
```

## Validate input and normalize to E.164

`PhoneRule::new()` automatically reads the sibling `phone_country` field when parsing national input, while `Captcha::keyed()` checks `captcha` against `captcha_key` and burns the challenge on first use:

```rust
use laravel::http::{Json, Request, StatusCode};
use laravel_rust_captcha::Captcha;
use laravel_rust_phone::{PhoneRule, phone};
use serde::Serialize;

#[laravel::input]
#[validate(anyone)]
pub struct CallbackRequest {
    #[validate(required)]
    name: String,
    #[validate(required, PhoneRule::new())]
    phone: String,
    /// An ISO 3166 code sent alongside national input, such as "US". `PhoneRule` reads it.
    phone_country: Option<String>,
    #[validate(required, Captcha::keyed())]
    captcha: String,
    captcha_key: String,
}

#[derive(Debug, Serialize)]
pub struct Callback {
    pub name: String,
    /// The number to store and dial, such as "+12025550123".
    pub phone: String,
    /// The number to show staff, such as "+1 202-555-0123".
    pub display: String,
}

/// `POST /callback`
pub async fn store(request: Request) -> laravel::Result<(StatusCode, Json<Callback>)> {
    let input = request.validate::<CallbackRequest>().await?;
    let number = phone(&input.phone).with_countries(input.phone_country.as_deref());
    let invalid = |_| laravel::abort(422);
    let callback = Callback {
        name: input.name,
        phone: number.format_e164().map_err(invalid)?,
        display: number.format_international().map_err(invalid)?,
    };
    // Store the callback or queue a notification here.
    Ok((StatusCode::CREATED, Json(callback)))
}
```

## Wire the provider and test validation, normalization and replay

Register `CaptchaServiceProvider` and call `CaptchaServiceProvider::configure_input` in your final `with_middleware` call so captcha input fields are never flashed back on redirect. In tests, seed a known keyed answer with `laravel_rust_captcha::testing::seed_keyed`:

```rust
use laravel::Application;
use laravel::testing::prelude::*;
use laravel_rust_captcha::{CaptchaServiceProvider, testing};
use serde_json::json;

fn app() -> Application {
    Application::configure()
        .for_testing(env!("CARGO_MANIFEST_DIR"))
        .with_providers(|providers| {
            providers.add(CaptchaServiceProvider::new());
        })
        .with_middleware(|middleware, config| {
            CaptchaServiceProvider::configure_input(middleware, config, &[]);
        })
        .with_routing(|routes, _| {
            routes.routes(|route| {
                route.post("/callback", store);
            });
        })
        .create()
}

async fn challenge(app: &Application, answer: &str) -> String {
    app.scope(async || testing::seed_keyed("default", answer).await.unwrap())
        .await
}

// 555-0100 to 555-0199 are reserved for fiction in North America.
#[tokio::test]
async fn a_valid_request_is_stored_in_e164() {
    let app = app();
    let key = challenge(&app, "x7k2p").await;

    let response = app
        .post("/callback")
        .json(json!({
            "name": "North Desk",
            "phone": "(202) 555-0123",
            "phone_country": "US",
            "captcha": "X7K2P",
            "captcha_key": key,
        }))
        .await;

    response.assert_status(201);
    assert_eq!(response.json()["phone"], "+12025550123");
    assert_eq!(response.json()["display"], "+1 202-555-0123");
}

#[tokio::test]
async fn a_wrong_answer_or_a_bad_number_is_refused() {
    let app = app();

    let key = challenge(&app, "x7k2p").await;
    let wrong = app
        .post("/callback")
        .json(json!({
            "name": "North Desk",
            "phone": "+12025550123",
            "captcha": "nope",
            "captcha_key": key,
        }))
        .await;
    wrong.assert_status(422);
    assert!(wrong.json()["errors"]["captcha"].is_array());

    let key = challenge(&app, "x7k2p").await;
    let bad = app
        .post("/callback")
        .json(json!({
            "name": "North Desk",
            "phone": "12",
            "phone_country": "US",
            "captcha": "x7k2p",
            "captcha_key": key,
        }))
        .await;
    bad.assert_status(422);
    assert!(bad.json()["errors"]["phone"].is_array());
}

#[tokio::test]
async fn an_answer_works_once() {
    let app = app();
    let key = challenge(&app, "x7k2p").await;
    let body = json!({
        "name": "North Desk",
        "phone": "+12025550123",
        "captcha": "x7k2p",
        "captcha_key": key,
    });

    app.post("/callback").json(body.clone()).await.assert_status(201);
    app.post("/callback").json(body).await.assert_status(422);
}
```

## Notes

- Don't call `laravel_rust_captcha::testing::*` outside tests; clients obtain real keys from `GET /captcha/api/default`.
- See each package's guide for production cache stores, rate limits and country rules: [Captcha](/captcha/) and [Phone numbers](/phone/).
