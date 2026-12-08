// Smoke-tests the custom domain with the shared deploy tool's own checks: version.json proves `commit`, every
// configured page answers with its content type and security headers, and the canonical link is right.
//
//   bun scripts/live-smoke.ts <ginger-sites tool dir> <commit>
//
// The deploy tool runs these checks only together with a zone cache purge, which the shared sites token cannot do
// on bowerbird.si (a separate Cloudflare account), so scripts/release.sh calls this after the deploy instead.
import path from 'node:path';

const [toolDir, commit] = process.argv.slice(2);
if (!toolDir || !/^[0-9a-f]{40}$/.test(commit ?? '')) {
  console.error('usage: bun scripts/live-smoke.ts <ginger-sites tool dir> <40-character commit>');
  process.exit(2);
}
const { loadSiteConfig } = await import(path.resolve(toolDir, 'deploy/config.ts'));
const { smokeOrigin } = await import(path.resolve(toolDir, 'deploy/smoke.ts'));
const config = await loadSiteConfig('ginger-sites.json');
const findings: string[] = await smokeOrigin(config.canonicalOrigin, config, commit, { versionAttempts: 20 });

// Every package in this build must be live, home page and docs, so a release never finishes without a newly listed
// package. The query string keeps an edge-cached 404 from an earlier deployment out of the answer. A newly listed
// package's path can still answer 404 for a few seconds after the deploy, so a page that doesn't answer 200 is
// tried again, with a fresh query string each time, for about 30 seconds before the release fails.
const ATTEMPTS = 7;
const RETRY_DELAY_MS = 5_000;

async function liveStatus(route: string): Promise<number> {
  let status = 0;
  for (let attempt = 1; attempt <= ATTEMPTS; attempt++) {
    const url = `${config.canonicalOrigin}${route}?release=${commit.slice(0, 12)}&attempt=${attempt}`;
    status = (await fetch(url, { redirect: 'manual' })).status;
    if (status === 200) return status;
    if (attempt < ATTEMPTS) await Bun.sleep(RETRY_DELAY_MS);
  }
  return status;
}

const manifest = JSON.parse(await Bun.file('.build/manifest.json').text());
const before = findings.length;
for (const pkg of manifest.packages as { slug: string }[]) {
  for (const route of [`/${pkg.slug}/`, `/${pkg.slug}/docs/`]) {
    const status = await liveStatus(route);
    if (status !== 200) findings.push(`${route} answered ${status} on the live domain after ${ATTEMPTS} attempts`);
  }
}
if (findings.length === before) console.log(`✓ ${config.canonicalOrigin}: all ${manifest.packages.length} packages answer`);
for (const finding of findings) console.error(`✗ ${finding}`);
process.exit(findings.length ? 1 : 0);
