# bowerbird-si/docs: agent instructions

The documentation site for Bowerbird's open-source packages (the `bowerbird-si` organisation), served at
<https://oss.bowerbird.si>. Packages can be for any ecosystem: Laravel for Rust, plain Rust, PHP, TypeScript and more.
Zola 0.23 builds it, Pagefind adds search, and the ginger-sites deploy tool uploads it to Cloudflare Pages (project
`bowerbird-oss`). The plan is the Linear project document "Docs site: plan" (project P-GIN-20, issue GIN-3065).
The generator choice is recorded in [docs/decisions/0001-static-site-generator.md](docs/decisions/0001-static-site-generator.md).

## Layout

| Path | What |
| --- | --- |
| `packages.toml` | The public catalog of approved packages and their pinned commits. |
| `scripts/sync.py` | Fetches each package at its pinned commit and writes its home page (`content/<slug>/_index.md`, from the package's `docs/home.toml`), its docs (`content/<slug>/docs/`, from `docs/`) and the Markdown twins |
| `scripts/facts.py` | Each package's facts (latest release, maintenance, framework range, MSRV, licence, links), read from its files at the pinned commit and checked against the catalog |
| `scripts/build.sh` | sync → Zola → twins, `llms.txt`, `_headers` → Pagefind → strict checks (`scripts/postbuild.py`) |
| `scripts/check.sh` | Everything a PR needs: unit tests, the publish-gate test, syntax, a strict production build |
| `scripts/release.sh` | Releases `main` from an operator box (rz) |
| `templates/`, `static/` | Tera 2 templates, CSS, the small JS (theme, search, copy buttons), fonts, the bird mark |
| `content/_index.md`, `about.md`, `how-we-build.md`, `testing-against-php.md`, `versioning.md`, `security.md` | The site's own pages (`SITE_PAGES` in `sync.py`, un-ignored in `.gitignore`). They summarise the package kit's (`bowerbird-si/package-kit`) `STANDARDS.md` and `SECURITY.md` at a pinned commit: say only what is true today, and bump the pin when those change. Other than the optional guides below, everything else in `content/` is generated and ignored by git. |
| `content/start.md`, `content/cookbook/` | Optional guides. The start page adds a home button and nav link, and cookbook recipes add a nav link and a generated recipe list. |
| `tests/` | `test_sync.py` (anchors, links, catalog) and `publish_gate.sh` (unapproved packages never reach production) |

## URLs

| URL | What | Source in the package repository |
| --- | --- | --- |
| `/<slug>/` | The package's home page: tagline, install, features, examples, credits, the docs index | `docs/home.toml` (optional; without it the catalog entry) |
| `/<slug>/docs/` | The docs overview, the entry point of the docs | `docs/index.md`; its links set the navigation order |
| `/<slug>/docs/<page>/` | One docs page | `docs/<page>.md` |
| `/<slug>/docs/<section>/` | Section overview and its page list | `docs/<section>/index.md` |
| `/<slug>/docs/<section>/<page>/` | A page in a section | `docs/<section>/<page>.md` |
| `/<slug>/docs/changelog/` | The changelog | `CHANGELOG.md` (when `changelog` is set) |
| `/<slug>.md`, `/<slug>/docs.md`, `/<slug>/docs/<page>.md` | Markdown twins, linked from `llms.txt` (section overview is `docs/<section>.md`; children are `docs/<section>/<page>.md`) | |

The optional `/start/` uses the ordinary site-page template. The `/cookbook/` intro lives at
`content/cookbook/_index.md`. A recipe in `content/cookbook/<slug>.md` uses normal Markdown with TOML
front matter containing `title`, `description`, `extra.ecosystem` and `extra.tested_with` (package
slugs mapped to tested versions). `extra.twin` can link to another recipe by its filename stem.
Use versions from the public catalog's current release line: the same minor before 1.0, or the same
major after that. Preview-only packages cannot be used in recipes.

Files and folders in `docs/` whose name starts with `_` or `.` (drafts, notes) are never published.

### Sections

For larger docs, add a folder such as `docs/examples/` with its own `index.md` and pages. Link to it
from `docs/index.md` as `examples/index.md` or `examples/`. Each index orders its own entries by link
order and can use H2 headings to group them. The section overview also lists its pages with their
descriptions. Do not nest sections or reuse a top-level page name as a section name. To publish an
unlinked page, list its path relative to `docs/` in `extra_pages` (for example, `examples/quickstart.md`).


## Rules

- **Each package's docs live in its own repository.** Never copy or edit package docs here. Change them in the
  package repository, then bump that package's `ref` in `packages.toml` in its own PR.
- **The public catalog lists only approved, public packages.** A package is approved when its approval-gate issue in
  P-GIN-20 is done. Until then it goes in the private preview overlay, `~/.config/bowerbird-oss/packages.preview.toml`
  on the box (mode 0600), never in this repository: its name, repository and commit would leak through git history.
  Production builds require `[readme] listed = true` in `kit.toml` when present, with `parity_badge` as a fallback.
- **Pin commits.** `ref` is a full 40-character SHA, ideally a release tag's commit, so the site never shows install
  steps for a crate that isn't published.
- **Ecosystem and wording.** Each package has an `ecosystem` (`laravel-rust`, `laravel-php`, `laravel-go`, `rust`, `php`,
  `typescript`, `python`, `go`, `tool`); the home page groups packages by it. Every page of a `laravel-*` package,
  and every site page while the site lists one, says "Community package, not affiliated with Laravel." Each package
  credits every project in `based_on`. It shows "Used in production across multiple projects" when `trust_line`
  is true and names Bowerbird when `used_in_bowerbird` is true; both default to false, and setting either is the
  owner's decision, which the site shows as given. Never name other projects.
- **Community link.** The navigation and footer link the Bowerbird community on Discord (`extra.community_url` in
  `zola.toml`, `COMMUNITY_URL` in `scripts/facts.py`). A catalogue entry with `community = true` also lists it in
  the package's links; set it only when the owner asks.
- **Facts come from the package, never from this repository.** The version and its date come from the changelog
  (Keep a Changelog headings), the licence, MSRV and framework range from the manifests, the links from the files
  that exist. The build checks the licence, status against the changelog, version against `Cargo.toml`, and
  released versions on crates.io or the Go module proxy. Packages with `kit.toml` supply status, maintenance,
  the trust line and Bowerbird usage in their `[package]` table. Older packages supply them in the catalogue.
  The docs site validates a port with its pinned kit commit on the kit's main branch.
- **Home pages stay factual.** `docs/home.toml` lives in the package repository and follows its README: every claim
  and example must be true there. No marketing copy for Bowerbird Cloud on package pages.
- **Public-site rules:** no email address, no `mailto:`, no personal names. Contact goes through GitHub issues (the
  Ginger contact form may come later). The checks fail the build on an email address, a `mailto:` link, or the
  owner's personal name anywhere in package docs, home-page data or the built site (search index included).
- **Names are checked by hash.** `scripts/blocked-names.sha256` lists SHA-256 hashes of the blocked names
  (`scripts/names.py hash "<name>"` makes one). Never write a blocked name in this repository, a commit message or
  a PR: tests use a made-up name with their own hash list.
- **Copyright holder is Bowerbird SI**, in `LICENSE`, the footer and any new file; MIT for the site code and every
  package (owner rule, 2026-12-04). The owner's personal name appears in no public file.
- **Bowerbird Cloud slot:** `[extra.bowerbird]` in `zola.toml` (byline and CTA) stays off and empty until the owner
  approves the wording and placement.
- **Package docs stay literal.** `skip_content_templating` keeps `{{ … }}` and `{% … %}` examples as written. Don't
  turn it off.
- **No heavy JavaScript.** The pages work without JS; JS only adds the theme toggle, search and copy buttons.

## Commands

```sh
scripts/build.sh --preview     # tailnet preview with the private overlay, at this checkout's dev URL
scripts/build.sh               # production build (public catalog only, anonymous fetches, strict checks)
scripts/check.sh               # what a PR must pass
scripts/sync.py check-package <dir> --slug S --ecosystem E [--entry FILE] [--kit-dir DIR] [--registry] [--json]
scripts/release.sh             # release main (operator box only)
```

The package kit's `oss-check` calls `check-package`. Its inferred defaults let the checks run on unpublished
checkouts. Real values come from the catalogue and can be supplied with `--entry`. Registry checks require
`--registry`. For a port, pass the local kit checkout with `--kit-dir`.

Preview: each checkout is served as a static site by `dev` (`dev.toml`: `stack = "static"`, `root = "public"`). Work
in a worktree under `~/Projects/worktrees/docs/<name>` and run `dev wt up` first: it gets its own URL,
`https://docs-<name>.rz.afai.cc`. Rebuild with `scripts/build.sh --preview` and reload. Don't start a dev server.

## Releases

PR checks run in GitHub Actions (`.github/workflows/check.yml`, `scripts/check.sh` on `ubuntu-24.04`, no credentials):
`bowerbird-si` repositories use GitHub-hosted runners, not Jog (owner decision, 2026-12-04), so the Ginger
workflow policy's Jog-only runner rule does not apply here. Releases run from rz with `scripts/release.sh`:

- it releases only a clean `main` equal to `origin/main`, one release at a time (a lock);
- it uses the private ginger-sites deploy tool at a pinned commit, exported into `.cache/`, never vendored here;
- the Cloudflare token comes from `ginger-infra/.secrets/cloudflare-ginger-sites.env` (`CF_SITES_DEPLOY_TOKEN`,
  Pages Write on the Ginger account); never print it;
- the deploy smoke-tests the immutable deployment URL and rolls back on failure; `scripts/live-smoke.ts` then checks
  `https://oss.bowerbird.si`, because the deploy tool's live checks need a zone purge the sites token can't do on
  bowerbird.si (a separate Cloudflare account);
- each release is recorded in `.ci/releases.jsonl` (commit, package refs, tool commit, deployment ID, artifact hash).

DNS: `oss.bowerbird.si` is a DNS-only CNAME to `bowerbird-oss.pages.dev` in the bowerbird.si zone, which lives in the
Bowerbird Cloudflare account and is managed with OpenTofu in bwb-cloud (`infra/live/cloudflare`).

## Git

Branches `docs/gin-<id>-<slug>`; every PR carries a `Linear: GIN-<id>` line (never an epic). Merge your own PR once
the `check` workflow passes and the preview is verified at 1440 and 390 px in both themes.

- **Commit as "Bowerbird SI" with the no-reply address.** This repository is public: no personal name or address
  may appear in new commits (owner rules, 2026-12-04). Set both per checkout:
  `git config user.name "Bowerbird SI"` and `git config user.email 5909558+ruttydm@users.noreply.github.com`.
- **The history was rewritten on 2026-12-04** (owner-approved) to remove the owner's name and addresses. A clone
  or branch from before then carries the old history: never push it. Re-clone, or `git fetch origin --prune` and
  `git reset --hard origin/main`, and delete old local branches.
- **Merge by fast-forward**, `git push origin <branch>:main` after rebasing onto `origin/main`, never with GitHub's
  merge button: until email privacy is on for the account, the button writes the account's address into the merge
  or squash commit.
- Never force-push `main`.
