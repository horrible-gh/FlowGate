import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join } from 'node:path'
import type { Plugin } from 'vite'

// Backport of the v0.2 notice generator: emits LICENSE.txt and
// THIRD_PARTY_NOTICES.txt into dist for the packages Rollup really bundled.
const text = (path: string) => readFileSync(path, 'utf8')

function packageRoot(id: string): string | undefined {
  const clean = id.replace(/^\0/, '').split('?')[0].replace(/\\/g, '/')
  if (!clean.includes('/node_modules/')) return
  let dir = dirname(clean)
  while (dirname(dir) !== dir) {
    // Nested package.json files that only set "type" have no name.
    const manifest = join(dir, 'package.json')
    if (existsSync(manifest) && JSON.parse(text(manifest)).name) return dir
    dir = dirname(dir)
  }
}

function licenseFiles(root: string): string[] {
  const files = readdirSync(root).sort()
    .filter(name => /^(licen[sc]e|copying|copyright|notice)(?:[._-].*|s)?$/i.test(name))
    .map(name => join(root, name))
    .filter(path => statSync(path).isFile())
  if (!files.some(path => /licen[sc]e|copying/i.test(path.slice(root.length)))) {
    throw new Error(`License text unresolved: ${root}`)
  }
  return files
}

export function collectNotices(moduleIds: string[], repoRoot: string): string {
  const roots = new Set(moduleIds.map(packageRoot).filter((root): root is string => !!root))
  const sections = Array.from(roots).map(root => {
    const meta = JSON.parse(text(join(root, 'package.json')))
    return `${meta.name}@${meta.version}\n\n${licenseFiles(root).map(text).join('\n\n')}`
  }).sort()
  sections.push(text(join(repoRoot, 'THIRD_PARTY_NOTICES.md')))
  const licenses = join(repoRoot, 'third_party', 'licenses')
  for (const name of readdirSync(licenses).sort()) {
    sections.push(`third_party/licenses/${name}\n\n${text(join(licenses, name))}`)
  }
  return `FlowGate v0.1 third-party notices\n\n${sections.join(`\n\n${'='.repeat(78)}\n\n`)}\n`
}

export default function thirdPartyNotices(repoRoot: string): Plugin {
  return {
    name: 'flowgate-third-party-notices',
    apply: 'build',
    generateBundle(_options, bundle) {
      const ids = Object.values(bundle).flatMap(item => item.type === 'chunk'
        ? Object.keys(item.modules).filter(id => item.modules[id].renderedLength > 0)
        : [])
      this.emitFile({ type: 'asset', fileName: 'THIRD_PARTY_NOTICES.txt', source: collectNotices(ids, repoRoot) })
      this.emitFile({ type: 'asset', fileName: 'LICENSE.txt', source: text(join(repoRoot, 'LICENSE')) })
    },
  }
}
