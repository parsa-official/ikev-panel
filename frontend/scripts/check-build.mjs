// Fails when the committed build in ../vpn/static/vpn/app/ is not what `npm run build` makes from this source.
// Used by CI: run `npm ci && npm run build`, then this script (it compares against git).
import { execSync } from 'node:child_process'

const out = execSync('git status --porcelain -- ../vpn/static/vpn/app', { encoding: 'utf8' }).trim()
if (out) {
  console.error('The committed admin app build is stale. Run `npm run build` in frontend/ and commit vpn/static/vpn/app/.')
  console.error(out)
  process.exit(1)
}
console.log('The committed build matches the source.')
