+++
title = "Security"
description = "How to report a vulnerability in a Bowerbird open-source package, what happens after you report it, and which versions get fixes."
+++

## Report a vulnerability privately

Use GitHub's private vulnerability reporting. Open the package's repository, go to the **Security** tab and choose **Report a vulnerability**. Each package's page on this site links to its security policy or straight to that form. Please don't open a public issue, pull request or discussion.

Include what you can: the package and version, the impact, a reproduction or proof of concept, and a suggested fix if you have one.

## What happens next

- We acknowledge your report within **3 working days**.
- Within **10 working days** we confirm or rule out the issue and share a plan.
- We fix confirmed issues in every supported version and publish a GitHub security advisory. The advisory credits you, unless you prefer not to be named. We request a CVE where appropriate.
- When a PHP package has both a Rust and a Go port here, we check both before publishing.

The full policy is the package kit's [`SECURITY.md`](https://github.com/bowerbird-si/package-kit/blob/674f84d0e38bc4f94ba731b536f47d2c28e697cb/SECURITY.md). A package's own `SECURITY.md` takes precedence where it has one.

## Supported versions

A package's own `SECURITY.md` lists its supported release lines and the date each one's support ends. Where it doesn't, the latest minor release gets all fixes. When a new framework minor forces a new package minor, the previous minor gets security fixes for three more months. [Versioning and support](/versioning/) explains the release lines.

## Scope

This covers vulnerabilities in our packages. Problems in Laravel for Rust, Laravel for Go or an upstream PHP package belong to those projects. Report them there; we're happy to help route a report.

## Security in the code

The [package standards](/how-we-build/) set these rules. Packages adopt them one at a time.

- **No telemetry.** A package contacts no server except where its documented purpose requires it.
- **Dependency checks.** CI checks dependencies for known advisories, with `cargo-deny` for Rust and `govulncheck` for Go.
- **Stricter rules for sensitive packages.** Packages for authentication, captchas, cryptography, signing, uploads and sessions, and parsers of untrusted input, need three things before each release: a written threat model, fuzz tests for every parser of untrusted input, and a review of the release by a maintainer who didn't write the change.
