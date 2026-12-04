+++
title = "About these packages"
description = "What Bowerbird's open-source packages are, how each one credits the work it builds on, and how to report a bug or contribute."
+++

Bowerbird publishes libraries and tools it builds and uses, under the [`bowerbird-si`](https://github.com/bowerbird-si) organisation on GitHub. Each package has a home page, which shows what it does and how to install it, and its own documentation.

## How a package credits its origins

- **Credit first.** Every package names the projects it is based on or ports, links to them, and says what it takes from each. Upstream licence notices ship with the package.
- **Tested against the original.** Where a package promises the same behaviour as an original, its tests compare against output recorded from that original.
- **Used before it is published.** Packages start out in our own work.

## Laravel packages

Several packages bring pieces of the PHP and Laravel ecosystem to [Laravel for Rust](https://github.com/laravel/rust-framework). **Community package, not affiliated with Laravel.** That holds for every one of them: Laravel is a trademark of its owner, and these packages are independent community work.

## Where the docs come from

Each package's documentation lives in that package's own repository, next to its code. This site builds every package from a pinned commit of its repository. Each page links to its exact source and has a Markdown version for tools and AI assistants. [`llms.txt`](/llms.txt) lists every page.

## How the packages are made

[How we build](/how-we-build/) summarises the rules every package follows. [Testing against PHP](/testing-against-php/) explains how ports prove they match the original, [Versioning and support](/versioning/) what a version number promises, and [Security](/security/) how to report a vulnerability.

## Questions, bugs and contributions

Open an issue in the package's repository on GitHub; every package page links to it. For the site itself, use the [docs repository](https://github.com/bowerbird-si/docs/issues). Contributions of any size are welcome, including ones made with AI coding agents; [How we build](/how-we-build/#contributing) and each repository's contributing guide explain how.
