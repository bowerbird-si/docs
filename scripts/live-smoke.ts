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
for (const finding of findings) console.error(`✗ ${finding}`);
process.exit(findings.length ? 1 : 0);
