+++
title = "AdminLTE dashboard with Oxblade and Gravatar"
description = "Build an AdminLTE dashboard in Laravel for Rust with Oxblade typed views, a compiled sidebar menu and Gravatar operator avatars."
[extra]
ecosystem = "laravel-rust"
[extra.tested_with]
gravatar = "0.1.0"
oxblade = "0.3.3"
oxblade-adminlte = "0.1.0"
+++

Admin panels typically combine a shared page shell, a compiled navigation menu, operator profile imagery and partial views refreshed independently. This recipe connects `oxblade`, `oxblade-adminlte` and `laravel-rust-gravatar` in Laravel for Rust, and checks the typed stat-cards partial statically with `oxblade::check::Checker`.

## Dependencies

```toml
[dependencies]
laravel = { package = "laravel-rust", version = "0.2.0" }
laravel-rust-gravatar = "0.1"
oxblade = "0.3"
oxblade-adminlte = { version = "0.1", features = ["laravel"] }
oxblade-laravel = "0.3"
serde = { version = "1", features = ["derive"] }
serde_json = "1"
```

## Templates

Put the full dashboard page in `resources/views/admin/dashboard.blade.html` extending `adminlte::page`:

```html
@extends('adminlte::page')

@section('title', 'Dashboard')

@section('content_header')
<div class="d-flex align-items-center gap-2">
  <img src="{{ avatar_url }}" alt="{{ operator_label }}" width="32" height="32" class="rounded-circle">
  <h1 class="m-0">Dashboard</h1>
</div>
@endsection

@section('content')
@include('admin.stats')
@endsection
```

Keep the stat cards in a typed partial at `resources/views/admin/stats.blade.html`:

```html
<div class="row" id="stats">
  @foreach (stat in stats)
  <div class="col-lg-3 col-6">
    <div class="small-box text-bg-{{ stat.tone }}">
      <div class="inner">
        <h3>{{ stat.value }}</h3>
        <p>{{ stat.label }}</p>
      </div>
    </div>
  </div>
  @endforeach
</div>
```

## Compile the menu, build the avatar URL and serve the views

```rust
use laravel::container::Inject;
use laravel::view::{View, view};
use laravel_rust_gravatar::{Fallback, Gravatar, Size};
use oxblade_adminlte::{Layout, MenuBindings, MenuBuilder};
use serde::Serialize;
use serde_json::json;

/// One stat card.
#[derive(Clone, Serialize, oxblade::Shape)]
pub struct Stat {
    pub label: String,
    pub value: u64,
    /// An AdminLTE colour: primary, success, warning or danger.
    pub tone: String,
}

/// The view model checked statically against `resources/views/admin/stats.blade.html`.
#[derive(Serialize, oxblade::Shape, oxblade::View)]
#[view("admin.stats")]
pub struct StatCards {
    pub stats: Vec<Stat>,
}

/// Routes, permissions and translations for menu entries. Defaults are enough here.
struct Bindings;

impl MenuBindings for Bindings {}

fn menu() -> serde_json::Result<MenuBuilder> {
    serde_json::from_value(json!([
        {"header": "Shop"},
        {"text": "Overview", "url": "/admin", "icon": "bi bi-speedometer2"},
        {"text": "Orders", "url": "/admin/orders", "icon": "bi bi-cart"},
        {"text": "Customers", "url": "/admin/customers", "icon": "bi bi-people"},
        {"text": "Reports", "icon": "bi bi-bar-chart", "submenu": [
            {"text": "Sales", "url": "/admin/reports/sales"},
            {"text": "Stock", "url": "/admin/reports/stock"},
        ]},
    ]))
}

fn stats() -> Vec<Stat> {
    let stat = |label: &str, value, tone: &str| Stat {
        label: label.into(),
        value,
        tone: tone.into(),
    };
    vec![
        stat("New orders", 150, "primary"),
        stat("Customers", 44, "success"),
        stat("Low stock", 7, "warning"),
    ]
}

/// The signed-in operator's display label and email address (from your session user).
#[derive(Clone)]
pub struct Operator {
    pub label: String,
    pub contact: String,
}

/// `GET /admin`: the whole page.
pub async fn dashboard(
    gravatar: Inject<Gravatar>,
    operator: Inject<Operator>,
) -> laravel::Result<View> {
    let layout = Layout::default().view("en");
    let menu = menu()?.compile("/admin", layout.topnav(), &Bindings);
    let size = Size::new(64)?;
    let avatar_url = gravatar
        .with()
        .size(size)
        .fallback(Fallback::Identicon)
        .url(&operator.contact)?
        .into_string();

    Ok(view(
        "admin.dashboard",
        json!({
            "layout": layout,
            "brand": "Example Shop",
            "menu": menu.view(),
            "operator_label": operator.label,
            "avatar_url": avatar_url,
            "stylesheet_url": "/vendor/adminlte/css/adminlte.min.css",
            "script_url": "/vendor/adminlte/js/adminlte.min.js",
            "stats": stats(),
        }),
    ))
}

/// `GET /admin/stats`: the typed cards partial alone, for periodic refreshes.
pub async fn stat_cards() -> laravel::Result<View> {
    oxblade_laravel::view(StatCards { stats: stats() })
}
```

## Register the providers and verify rendering plus static view checking

Register `BladeServiceProvider`, `AdminLteServiceProvider` and `GravatarServiceProvider`, test both routes, and verify `admin.stats` statically against `StatCards`:

```rust
use laravel::Application;
use laravel::testing::prelude::*;
use laravel_rust_gravatar::GravatarServiceProvider;
use oxblade_adminlte::AdminLteServiceProvider;
use oxblade_laravel::{BladeEngine, BladeServiceProvider};

fn app(operator: Operator) -> Application {
    Application::configure()
        .for_testing(env!("CARGO_MANIFEST_DIR"))
        .with_services(move |services| {
            services.instance(operator);
        })
        .with_providers(|providers| {
            providers.add(BladeServiceProvider::new(|_| BladeEngine::new()));
            providers.add(AdminLteServiceProvider);
            providers.add(GravatarServiceProvider);
        })
        .with_routing(|routes, _| {
            routes.web(|route| {
                route.get("/admin", dashboard);
                route.get("/admin/stats", stat_cards);
            });
        })
        .create()
}

#[test]
fn the_stat_cards_template_matches_its_view_model() {
    use oxblade::{
        Shape,
        check::Checker,
        engine::Environment,
        loader::{MemoryLoader, Source},
        shape::{Direction, TypeRegistry},
        span::SourceMap,
    };

    let env = Environment::builder(MemoryLoader::new()).build();
    let source = include_str!("../resources/views/admin/stats.blade.html");
    let mut sources = SourceMap::new();
    let parsed = env
        .parse_source(&Source::new("admin.stats", source), &mut sources)
        .expect("parse should succeed");
    assert!(parsed.errors.is_empty(), "{:?}", parsed.errors);

    let mut registry = TypeRegistry::default();
    let shape = StatCards::describe(&mut registry, Direction::Serialize);
    let checker = Checker::new(&registry, &sources, &());
    let scope = checker.scope(shape);
    let report = checker.check(&parsed.template, &scope);
    report.assert_clean(&sources);
}
```

## Notes

- `AdminLteServiceProvider` registers the `adminlte::` views from an embedded bundle rather than a directory on disk, so static whole-app `blade:check` requires published AdminLTE views on disk if you want it to resolve `@extends('adminlte::page')`; checking typed partials with `oxblade::check::Checker` works with embedded package layouts as shown above.
- See each package's guide for assets, plugins, menu permissions and Gravatar configuration: [Blade templates](/oxblade/), [Oxblade AdminLTE](/oxblade-adminlte/) and [Gravatar](/gravatar/).
