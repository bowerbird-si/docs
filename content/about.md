+++
title = "About these packages"
description = "What the packages on this site are, how they relate to Laravel, where their docs come from, and how to report a bug or contribute."
+++

Read the launch post: [224 Laravel packages for Rust and Go](/launch/).

The packages on this site are ports of PHP packages to [Laravel for Rust](https://github.com/laravel/rust-framework) and [Laravel for Go](https://github.com/laravel/go-framework). Bowerbird publishes them under the [`bowerbird-si`](https://github.com/bowerbird-si) organisation on GitHub. Each package has a page that says what it does, how to install it and how closely it matches the PHP original, followed by its full documentation.

## What every package shares

- **Credit first.** A package names every project it ports or builds on, links to it and says what it takes from it. Upstream licence notices ship with the package.
- **Tested against PHP.** A port's expected results are recorded by running the original PHP package. [Testing against PHP](/testing-against-php/) explains the method.
- **Facts from the package itself.** The status, latest release, framework range and parity shown here are read from the package's own files. The site's build fails when they disagree with its catalogue.
- **MIT licence.** Copyright Bowerbird SI.

## Not affiliated with Laravel

**Community package, not affiliated with Laravel.** That holds for every package here: Laravel is a trademark of its owner, and these packages are independent community work.

## Where the docs come from

Each package's documentation lives in its own repository, next to the code. This site builds every package from a pinned commit, so each page matches a known version and links to its exact source. Every page also has a Markdown version for tools and AI assistants; [`llms.txt`](/llms.txt) lists them all.

## More about how the packages are made

- [How we build](/how-we-build/): the rules every package follows.
- [Testing against PHP](/testing-against-php/): how a port proves it matches the original.
- [Versioning and support](/versioning/): what a version number promises.
- [Security](/security/): how to report a vulnerability.

## Questions, bugs and contributions

Open an issue in the package's repository; every package page links to it. For the site itself, use the [docs repository](https://github.com/bowerbird-si/docs/issues). Contributions of any size are welcome, including ones made with AI coding agents. [How we build](/how-we-build/#contributing) and each repository's contributing guide explain how.
