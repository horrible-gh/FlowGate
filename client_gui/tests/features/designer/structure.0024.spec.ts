import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as DesignerFeature from '@/features/designer'

// source-level guards for the Designer File Explorer boundary
// that a DOM test cannot see. Scope adjusted in the earlier change: the
// public surface is the whole features/designer boundary (0023 + 0024 + 0025 Shell), the
// fixed file list covers only what 0024 owns (projectExplorer/ is pinned by the 0023 spec,
// shell/ by structure.0025), and the import / Base literal guards still cover all of
// features/designer.
const SRC = resolve(__dirname, '../../../src')
const DESIGNER = join(SRC, 'features/designer')

function filesUnder(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    return statSync(full).isDirectory() ? filesUnder(full) : [full]
  })
}

const rel = (file: string) => relative(SRC, file).replace(/\\/g, '/')
const read = (file: string) => readFileSync(file, 'utf8')
const importsOf = (src: string) => [...src.matchAll(/^\s*import\s[^'"]*['"]([^'"]+)['"]/gm)].map((m) => m[1])
const FILES = filesUnder(DESIGNER).filter((f) => /\.(ts|vue)$/.test(f))

describe('features/designer structure (0024 T0005)', () => {
  it('exposes only ProjectExplorer, DesignerFileExplorer and DesignerShell at runtime', () => {
    expect(Object.keys(DesignerFeature).sort()).toEqual(['DesignerFileExplorer', 'DesignerShell', 'ProjectExplorer'])
  })

  // the right Tool Panel also mounts the Conversation and Git parts, through
  // their public surfaces only (each part owns its own API; the Designer still owns none).
  // the Inspector features call the document API through
  // the features/document public surface.
  // the Inspector's openDocument.ts opens the in-tab document window through the
  // features/documentWindow public surface.
  it('owns no API/transport/store of its own: data comes only through the features/project public surface', () => {
    for (const file of FILES) {
      for (const spec of importsOf(read(file))) {
        // F91-3: the parts moved out of the Designer (palette, Q&A, gate, notifications, Flow attachments, project tree).
        if (/^@\/features\/((palette|qna|gate|notifications|flowAttachments)\/|project\/(cardIds|useInspectorResource|explorer\/))/.test(spec)) continue
        expect(spec, rel(file)).not.toMatch(/^@shared\/|^axios$|^pinia$|^vue-router$|^@\/features\/(?!(project|conversation|git|document|documentWindow|files)$)/)
        expect(spec, rel(file)).not.toMatch(/features\/project\/(api|store|types)/)
      }
    }
  })

  it('has no Base branch name literal or fallback anywhere in the Designer explorer or the Flow API wrappers', () => {
    const sources = [...FILES, ...filesUnder(join(SRC, 'features/files')), join(SRC, 'features/project/api.ts')]
    for (const file of sources) {
      const src = read(file)
      expect(src, rel(file)).not.toMatch(/['"`]main['"`]/)
      expect(src, rel(file)).not.toMatch(/(\|\||\?\?)\s*['"`](master|develop|trunk|v\d[\w.]*)['"`]/)
    }
  })

  it('keeps the Toolbar / Scope / Filter / Tree / Folder / File split and shares only thin row primitives', () => {
    const OWNED = /^(features\/designer\/(fileExplorer\/|index\.ts$)|components\/explorer\/)/
    const SHARED_ROWS = filesUnder(join(SRC, 'components/explorer'))
    const names = [...FILES, ...SHARED_ROWS].map(rel).filter((name) => OWNED.test(name)).sort()
    expect(names).toEqual([
      'features/designer/index.ts',
      'components/explorer/ExplorerIcon.vue',
      'components/explorer/ExplorerRowFrame.vue',
      'components/explorer/TreeCaret.vue',
    ].sort())
    for (const file of SHARED_ROWS) {
      expect(importsOf(read(file)), rel(file)).toEqual([])
    }
  })
})
