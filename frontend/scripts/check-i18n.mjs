// Every t('key') used in src/ must exist in en.js AND fa.js, and both files must have the same keys.
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'
import en from '../src/i18n/en.js'
import fa from '../src/i18n/fa.js'

const flat = (o, p = '') => Object.entries(o).flatMap(([k, v]) => (typeof v === 'object' ? flat(v, p + k + '.') : [p + k]))
const enKeys = new Set(flat(en))
const faKeys = new Set(flat(fa))
const files = []
const walk = (d) => { for (const f of readdirSync(d)) { const p = join(d, f); if (statSync(p).isDirectory()) walk(p); else if (/\.(vue|js)$/.test(f)) files.push(p) } }
walk(new URL('../src', import.meta.url).pathname)
const used = new Set()
for (const f of files) for (const m of readFileSync(f, 'utf8').matchAll(/\b[tT]\('([a-z_0-9]+(?:\.[a-z_0-9]+)+)'/g)) used.add(m[1])
for (const p of ['reset.none', 'reset.daily', 'reset.weekly', 'reset.monthly']) used.add(p) // built as 'reset.' + value
const problems = []
for (const k of used) { if (!enKeys.has(k)) problems.push(`missing in en.js: ${k}`); if (!faKeys.has(k)) problems.push(`missing in fa.js: ${k}`) }
for (const k of enKeys) if (!faKeys.has(k)) problems.push(`in en.js but not fa.js: ${k}`)
for (const k of faKeys) if (!enKeys.has(k)) problems.push(`in fa.js but not en.js: ${k}`)
if (problems.length) { console.error(problems.join('\n')); process.exit(1) }
console.log(`i18n OK: ${enKeys.size} keys in en and fa, ${used.size} used`)
