+++
title = "224 Laravel packages for Rust and Go"
description = "PHP packages from the Laravel world, ported to Laravel for Rust and Laravel for Go. 194 of the 224 are tested against the PHP original."
+++

*24 December 2026*

If you move a Laravel app to Rust or Go, your views don't have to be rewritten by hand. One command converts a folder of Blade templates:

```sh
cargo install --locked oxblade-cli
oxblade migrate resources/views --out next/resources/views
```

This PHP Blade view

```blade
@forelse ($posts as $post)
    <x-card :title="$post->title" :featured="$post->views > 1000">
        <p>{{ Str::limit($post->excerpt, 120) }}</p>
        <a href="{{ route('posts.show', $post) }}">{{ __('Read more') }}</a>
    </x-card>
@empty
    <p>{{ __('No posts yet.') }}</p>
@endforelse
```

becomes this one:

```blade
@forelse (post in posts)
    <x-card :title="post.title" :featured="post.views > 1000">
        <p>{{ str::limit(post.excerpt, 120) }}</p>
        <a href="{{ route('posts.show', post) }}">{{ __('Read more') }}</a>
    </x-card>
@empty
    <p>{{ __('No posts yet.') }}</p>
@endforelse
```

The markup stays the same; the PHP expressions become Rust-style ones. What the command can't convert safely, it marks for you instead of guessing. The example shows part of a page, exactly as version 0.8.0 converts it.

There is a converter for Go too. It converts the same view, except for the `route()` link: that one it marks for you to finish. Start with [oxblade for Rust](/oxblade/docs/migrating-from-php/) or [goblade for Go](/goblade/docs/migration/).

## What there is today

The converters come with our Blade packages. In total, this site has 224 packages: 115 for [Laravel for Rust](https://github.com/laravel/rust-framework) and 109 for [Laravel for Go](https://github.com/laravel/go-framework). Nearly all of them exist in both languages, and most can also be used in plain Rust or Go, without Laravel.

Most are ports of PHP packages that Laravel developers already use. Some examples:

- **Views:** [Blade templates](/oxblade/), [reactive components](/oxwire/) that use Livewire's own JavaScript, [icons](/oxblade-icons/)
- **Files:** [Excel](/excel/), [CSV](/csv/), [PDF](/pdf/), [images](/image/)
- **Sign-in:** [JWT](/jwt-auth/), [SAML](/saml2/), [two-factor codes](/google2fa/)
- **Payments and validation:** [money](/money/), [IBAN](/iban/), [phone numbers](/phone/)
- **Notifications:** [Telegram](/telegram/), [Discord](/discord/), [web push](/webpush/)

They work with version 0.5 of both frameworks, released on 22 December.

## Tested against PHP

For 194 of the 224 packages, we ran the original PHP package and recorded what it returns. The port has to give the same results. Where it deliberately behaves differently, its docs say where and why. [Testing against PHP](/testing-against-php/) explains how this works.

The other 30 either follow a standard or a service's API, or have their own test suites. The Blade engine for Rust, for example, is compared with Laravel's own output in 1,025 cases. Each package's page says what it is based on.

## Before you use them

All packages are still marked alpha. They are released, documented and tested, but details can change between minor versions. Each change is in the package's changelog, and [Versioning and support](/versioning/) says how long older versions get fixes.

## Get started

Find a package on the [home page](/) and add it to your app:

```sh
cargo add laravel-rust-iban
go get github.com/bowerbird-si/laravel-go-iban
```

[Get started](/start/) explains the next steps for both languages.

## Help out

Issues and pull requests are welcome, small ones too, and so are contributions written with AI tools. Every contribution is judged by its tests and by review. If something behaves differently from the PHP package you know, please open an issue in that package's repository.

These are community packages, not affiliated with Laravel.
