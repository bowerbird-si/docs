# bowerbird-si/docs

The documentation site for Bowerbird's open-source libraries and tools, served at
[oss.bowerbird.si](https://oss.bowerbird.si). Each package gets a home page at `/<package>/` and its documentation at
`/<package>/docs/`.

Each package's home page data (`docs/home.toml`) and documentation (`docs/*.md`) live in that package's own repository.
This site pulls them in at build time from pinned commits listed in [`packages.toml`](packages.toml), adds
GitHub-compatible anchors, a Markdown version of every page and
[`llms.txt`](https://oss.bowerbird.si/llms.txt), and builds with [Zola](https://www.getzola.org) and
[Pagefind](https://pagefind.app).

```sh
scripts/build.sh               # production build into public/ (Python 3.11+, git, curl; Zola and Pagefind are fetched)
python3 -m unittest discover -s tests
tests/publish_gate.sh
```

Found a mistake in a package's docs? Open an issue or pull request in that package's repository; every page links to
its source. For the site itself, open an issue here.

The Laravel packages are community packages, not affiliated with Laravel.
