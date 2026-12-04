+++
title = "About these packages"
description = "What the bowerbird-si packages are, how each one follows its PHP original, and how to report a bug or contribute."
+++

The `bowerbird-si` packages are open-source packages for [Laravel for Rust](https://github.com/laravel/rust-framework). Each one brings over a piece of the PHP ecosystem that Laravel developers rely on, such as a helper or an integration, and keeps its behaviour and output.

**Community packages, not affiliated with Laravel.** Laravel is a trademark of its owner. These packages are independent community work.

## How a package follows its original

- **Credit first.** Every package names the PHP package it is based on, links to it, and says what it follows and where it differs. Upstream licence notices ship with the package.
- **Tested against PHP.** Where a package promises the same output as PHP, its tests compare against output recorded from the PHP original.
- **Used before it is published.** Packages start out in our own apps, which are being rewritten on Laravel for Rust.

## Where the docs come from

Each package's documentation lives in that package's own repository, next to its code. This site builds every section from a pinned commit of that repository. Each page links to its exact source and has a Markdown version for tools and AI assistants. [`llms.txt`](/llms.txt) lists every page.

## Questions, bugs and contributions

Open an issue in the package's repository on GitHub; every package page links to it. For the site itself, use the [docs repository](https://github.com/bowerbird-si/docs/issues). Each repository's contributing guide explains how to add a test or a fix.
