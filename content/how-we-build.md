+++
title = "How we build"
description = "The rules every Bowerbird open-source package follows: licence and credit, docs, tests against the original, releases and security."
+++

Every package is built to the same written rules, published as [`STANDARDS.md`](https://github.com/bowerbird-si/package-kit/blob/674f84d0e38bc4f94ba731b536f47d2c28e697cb/STANDARDS.md) in the package kit, `bowerbird-si/package-kit`. This page is the short version.

Packages move onto these rules one at a time. Where a package doesn't meet one yet, its page on this site shows the facts as they are.

## In every repository

- **MIT licence, copyright Bowerbird SI.** Third-party notices stay exactly as their authors wrote them, and bundled assets ship with their own licence files.
- **Credit first.** The README names every project a package is based on, links to it and says what the package takes from it.
- **Docs next to the code.** User documentation lives in the package's `docs/` folder. This site builds it from a pinned commit, so every page matches a known version of the code and links to its source.
- **Facts from the package itself.** The status, maintenance, latest release, framework range and minimum Rust or Go version shown here are read from the package's own files. The site's build fails when its catalogue disagrees with them.
- **No telemetry.** A package never phones home or counts installs.

## Ports of PHP packages

- **PHP is the reference.** Expected results come from running the original PHP package, never from writing them by hand. [Testing against PHP](/testing-against-php/) explains the method.
- **Every ability is accounted for.** A port lists each ability of the original as covered by tests, deliberately different with a reason, or planned. A release claims only what its tests cover.
- **Differences are written down.** Where a port behaves differently from PHP, its docs say where and why.

## Code

- **Rust:** no `unsafe` code without a written justification, a doc comment on every public item, and no `unwrap` or `expect` in library code. Errors are typed.
- **Go:** `gofmt`, `go vet` and staticcheck are clean, every exported name is documented, and examples are runnable `Example` functions.
- **Small dependency lists.** Each new dependency is justified in the pull request that adds it.
- **Speed claims are measured.** A README makes a speed claim only with a benchmark anyone can rerun.

## Releases and versions

- A maintainer decides when to release. Merging code never publishes it.
- Rust crates are published from CI with crates.io trusted publishing, so no personal token is involved.
- Version numbers follow one policy across all packages: [Versioning and support](/versioning/).
- Vulnerabilities are reported privately: [Security](/security/).

## Contributing

Issues and pull requests of any size are welcome, including ones written with AI coding agents. Every contribution is judged the same way: by its tests and by review.

Fork the repository, make the change on a branch and open a pull request. The tests and checks must pass. Use your own Git identity, and say in the pull request what you changed and how you tested it. Large changes start with an issue, so the design is agreed before the code. Each repository's `CONTRIBUTING.md` has the details, and the package's page on this site links to it where there is one.
