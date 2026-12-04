# 0001: Zola 0.23 with Pagefind for oss.bowerbird.si

Status: accepted, 4 December 2026 (GIN-3066). Reviewed by Codex `gpt-6.2-astra` at reasoning effort xhigh.

## Context

The site documents Laravel for Rust packages, so its pages are full of MiniJinja and Blade examples (`{{ … }}`,
`{% … %}`). It needs:

- a really fast static build;
- a single-binary install;
- build-time highlighting for Rust, Blade, TOML and MiniJinja;
- client-side search;
- light and dark themes;
- no heavy JavaScript framework.

## Benchmark

The machine is rz, a Ryzen 5 3600 with 12 threads. Each figure is the median of 5 warm runs. The corpus is the 11
real docs pages of laravel-rust-format, copied into 8 package sections: 88 pages, and 2,200 pages for the large run.
Every tool renders comparable minimal templates with highlighting on.

| Tool | Install | 88 pages | 2,200 pages | Build-time highlighting | Blade |
| --- | --- | --- | --- | --- | --- |
| Hugo 0.171.0 | Go binary, 61 MB | 68 ms | 845 ms | Chroma | no |
| **Zola 0.23.6** | Rust binary, 51 MB | 149 ms; 231–247 ms with its own search index | 2.8 s; about 4.0 s with its index | giallo (VS Code grammars, light and dark through CSS `light-dark()`) | **yes** |
| mdBook 0.5.4 | Rust binary, 13 MB | 173 ms | 11.3 s | none: highlight.js runs in the browser | no |
| Marmite 0.4.3 | Rust binary, 185 MB | 541 ms | 64.2 s | none: highlighting runs in the browser | no |
| Custom spike: pulldown-cmark, giallo, MiniJinja, rayon | our crate | ~290 ms | ~0.6–0.8 s | giallo | yes |
| Pagefind 1.6.0, index only | Rust binary, 10 MB | 122 ms | 1.0–1.8 s | n/a | n/a |

The spike has no sitemap, link checks or collections, so its figures are the fastest case possible. Astro Starlight
is complete and credible as well, but it needs a Node toolchain and its dependency upkeep.

## Decision

Zola 0.23.6 builds the site, with these settings:

- `skip_content_templating = ["**/*.md"]`, so template examples in package docs stay literal. By default Zola 0.23
  treats `{{ … }}` in Markdown as Tera, even inside code. The setting is verified by `tests/publish_gate.sh`.
- `error_on_missing_language = true`.

Pagefind 1.6.0 provides search, instead of Zola's built-in index:

- Zola's index is a single file, 1.3 MB already for 88 pages.
- Pagefind loads small chunks on demand.

Both binaries are pinned and checksummed in `scripts/tools.sh`.

## Consequences

- **Anchors.** Zola's own heading anchors differ from GitHub's, so `scripts/sync.py` writes explicit GitHub-compatible
  IDs. Links written for GitHub keep working.
- **Templates.** They are Tera 2. Zola 0.23 replaced macros with components, and `}}` ends a tag even inside a map
  literal, so graphs are built with `{% set %}`.
- **No HTML minification.** The shared ginger-sites checks read quoted attributes.
- **Generator package.** A Laravel for Rust static site generator is planned as its own package (GIN-3072, "Static:
  plan"). This site can move to it once it reaches parity. The catalog and sync don't depend on Zola, so the move only
  costs the templates.
