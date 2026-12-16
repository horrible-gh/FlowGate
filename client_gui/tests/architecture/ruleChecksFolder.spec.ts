import { describe, expect, it } from 'vitest'
import { fakeTree } from '@testkit/rules/fakeTree'
import {
  allowedPathViolations, consumerViolations, directEntries, directFiles, exactImportViolations, filesUnder, FORBIDDEN, importBugLines, importPresenceViolations,
  importViolations, lineCountViolations, listDifference, NOT_ALLOWED, pathViolations, readClientFile, readFiles, readFolder, readSource, sourceExists,
  splitViolations, textViolations, unscopedStyleViolations,
} from '@testkit/rules/folderRules'
import type { SourceFile } from '@testkit/rules/folderRules'

const file = (text: string, path = 'a.ts'): SourceFile => ({ path, text })
const SAMPLE = file("import x from 'vue'\nimport y from '@shared/api'\nimport z from './z'\n")

describe('folder rules on small trees', () => {
  it('reads the nested files of a folder with their text and leaves out hidden files and other kinds', () => {
    const { roots } = fakeTree({ src: { 'a/x.ts': '1', 'a/.hidden.ts': '2', 'a/b/y.vue': '3', 'a/z.css': '4' } })
    expect(readFolder(roots.srcRoot, 'a')).toEqual([{ path: 'b/y.vue', text: '3' }, { path: 'x.ts', text: '1' }])
    expect(readFolder(roots.srcRoot, 'a', { recursive: false, extensions: /\.css$/ })).toEqual([{ path: 'z.css', text: '4' }])
  })

  it('compares two lists as multisets and names what is missing and what is extra', () => {
    expect(listDifference(['a', 'b', 'b'], ['a', 'b', 'c'])).toEqual(['missing: c', 'unexpected: b'])
    expect(listDifference(['b', 'a'], ['a', 'b'])).toEqual([])
  })

  it('names the paths that are missing and the paths that must not exist', () => {
    const { roots } = fakeTree({ src: ['a.ts'] })
    expect(pathViolations(roots.srcRoot, { present: ['a.ts', 'nope.ts'], absent: ['a.ts', 'gone.ts'] })).toEqual(['missing: nope.ts', 'must not exist: a.ts'])
    expect(allowedPathViolations(['a.ts', 'b.js'], /\.ts$/, ['c.ts'])).toEqual(['not allowed here: b.js', 'missing: c.ts'])
  })

  it('names an import that is not allowed, one that is forbidden and one that is used outside its files', () => {
    expect(importViolations([SAMPLE], { allowed: [/^vue$/, /^\.\//] })).toEqual(["a.ts: import '@shared/api' is not on the allowed list"])
    expect(importViolations([SAMPLE], { forbidden: /^@shared\// })).toEqual(["a.ts: import '@shared/api' is forbidden here"])
    expect(importViolations([SAMPLE], { confined: [{ pattern: /^@shared\//, only: ['b.ts'] }] })).toEqual(["a.ts: import '@shared/api' is allowed only in b.ts"])
  })

  it('passes what is allowed, confined to its file or named as an exception', () => {
    expect(importViolations([SAMPLE], { allowed: [/^vue$/, /^\.\//, /^@shared\//] })).toEqual([])
    expect(importViolations([SAMPLE], { confined: [{ pattern: /^@shared\//, only: ['a.ts'] }] })).toEqual([])
    expect(importViolations([SAMPLE], { forbidden: /^@shared\//, except: (path, specifier) => path === 'a.ts' && specifier === '@shared/api' })).toEqual([])
    expect(importViolations([SAMPLE], { forbidden: /^@shared\//, prepare: (_path, text) => text.replace(/^import y.*$/m, '') })).toEqual([])
  })

  it('names a banned word in the text of a file', () => {
    expect(importViolations([file("void fetch('x')\n")], { body: /fetch\(/ })).toEqual(["a.ts: uses 'fetch('"])
    expect(textViolations([file('localStorage.clear()')], [{ pattern: /localStorage/, reason: 'storage' }])).toEqual(["a.ts: storage ('localStorage')"])
  })

  it('compares the imports of one file with an exact list and checks what a file must and must not import', () => {
    expect(exactImportViolations(SAMPLE, ['vue', './z'])).toEqual(['a.ts: import unexpected: @shared/api'])
    expect(exactImportViolations(SAMPLE, ['vue', '@shared/api', './z'])).toEqual([])
    expect(importPresenceViolations(SAMPLE, { has: ['vue', 'x'], lacks: ['./z'] })).toEqual(["a.ts: does not import 'x'", "a.ts: imports './z'"])
  })

  it('names files that are too long and style tags that are not scoped', () => {
    expect(lineCountViolations([file('a\nb\nc'), file('a\nb', 'short.ts')], 3)).toEqual(['a.ts: 3 lines, it must stay under 3'])
    expect(unscopedStyleViolations([file('<style>a{}</style>\n<style scoped>b{}</style>', 'a.vue')])).toEqual(['a.vue: <style>'])
  })

  it('names a file that mentions a part and is not on the list of its users', () => {
    const { roots } = fakeTree({
      src: {
        'features/designer/A.vue': "import x from '@/features/git'\n",
        'features/designer/B.vue': "const s = '@/features/git'\n",
        'features/other/C.ts': "import x from '@/features/git'\n",
      },
    })
    const expectation = { folder: 'features/designer', mention: /features\/git/, users: ['features/designer/A.vue'], imports: { 'features/designer/A.vue': ['@/features/git'] } }
    expect(consumerViolations(roots.srcRoot, expectation)).toEqual(['users unexpected: features/designer/B.vue'])
    expect(consumerViolations(roots.srcRoot, { ...expectation, users: ['features/designer/A.vue', 'features/designer/B.vue'] })).toEqual([])
    expect(consumerViolations(roots.srcRoot, { ...expectation, users: ['features/designer/A.vue', 'features/designer/B.vue'], imports: { 'features/designer/A.vue': ['@/features/files'] } }))
      .toEqual(['features/designer/A.vue: import missing: @/features/files', 'features/designer/A.vue: import unexpected: @/features/git'])
  })

  it('lists the files under a folder, its direct entries and its direct files', () => {
    const { roots } = fakeTree({ src: { 'a/x.ts': '1', 'a/b/y.ts': '2', 'a/.hidden': '3' } })
    expect(filesUnder(roots.srcRoot, 'a')).toEqual(['b/y.ts', 'x.ts'])
    expect(directEntries(roots.srcRoot, 'a')).toEqual(['.hidden', 'b', 'x.ts'])
    expect(directFiles(roots.srcRoot, 'a')).toEqual(['.hidden', 'x.ts'])
    expect(filesUnder(roots.srcRoot, 'a/b')).toEqual(['y.ts'])
  })

  it('reads named files in the given order, one source text and a file above src, and tells whether a path exists', () => {
    const { roots } = fakeTree({ src: { 'a.ts': 'A', 'sub/b.ts': 'B', '../package.json': '{}' } })
    expect(readFiles(roots.srcRoot, ['sub/b.ts', 'a.ts'])).toEqual([{ path: 'sub/b.ts', text: 'B' }, { path: 'a.ts', text: 'A' }])
    expect(readSource(roots.srcRoot, 'a.ts')).toBe('A')
    expect(readClientFile(roots.srcRoot, 'package.json')).toBe('{}')
    expect(sourceExists(roots.srcRoot, 'a.ts')).toBe(true)
    expect(sourceExists(roots.srcRoot, 'nope.ts')).toBe(false)
    expect(() => readFiles(roots.srcRoot, ['nope.ts'])).toThrow()
  })

  it('splits violation lines into the ones a known bug explains and the rest, and keeps the order', () => {
    expect(splitViolations(['a: x', 'b: y', 'c: x'], /: x$/)).toEqual({ known: ['a: x', 'c: x'], rest: ['b: y'] })
    expect(splitViolations(['b: y'], /: x$/)).toEqual({ known: [], rest: ['b: y'] })
    expect(splitViolations(['a: x'], /: x$/)).toEqual({ known: ['a: x'], rest: [] })
    expect(splitViolations([], /: x$/)).toEqual({ known: [], rest: [] })
  })

  it('splits violation lines by exact text: a listed line explains one line of the same text and a new line of the same kind stays in the rest', () => {
    const lines = ["a.ts: import 'x' is forbidden here", "a.ts: import 'x' is forbidden here", "b.ts: import 'x' is forbidden here", "a.ts: import 'y' is forbidden here"]
    expect(splitViolations(lines, [lines[0]!])).toEqual({ known: [lines[0]], rest: [lines[1], lines[2], lines[3]] })
    expect(splitViolations(lines, [lines[0]!, lines[0]!, lines[2]!])).toEqual({ known: [lines[0], lines[1], lines[2]], rest: [lines[3]] })
    expect(splitViolations(lines, [])).toEqual({ known: [], rest: lines })
    expect(splitViolations([], [lines[0]!])).toEqual({ known: [], rest: [] })
  })

  it('writes the exact import lines of a known bug the way the import judgment words them, one line per listed specifier', () => {
    const known = { 'a.ts': ['@shared/api', '@shared/api'], 'b.ts': ['./z'] }
    expect(importBugLines(known, FORBIDDEN)).toEqual(["a.ts: import '@shared/api' is forbidden here", "a.ts: import '@shared/api' is forbidden here", "b.ts: import './z' is forbidden here"])
    expect(importBugLines({ 'a.ts': ['@shared/api'] }, NOT_ALLOWED)).toEqual(importViolations([SAMPLE], { allowed: [/^vue$/, /^\.\//] }))
    expect(importBugLines({}, NOT_ALLOWED)).toEqual([])
  })
})
