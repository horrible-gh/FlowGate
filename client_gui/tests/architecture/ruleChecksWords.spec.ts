import { describe, expect, it } from 'vitest'
import { resolve } from 'node:path'
import { fakeTree } from '@testkit/rules/fakeTree'
import {
  appDictionaryParts, clientFolders, codeFilesOf, nativeDialogViolations, productNameLiteralViolations, removedNameViolations, slotLineKeyViolations,
} from '@testkit/rules/forbiddenText'
import { anyModuleSpecifiers, importRefs, importSpecifiers, importStatements, moduleSpecifiers } from '@testkit/rules/importScan'
import { areaPrefixViolations, documentApiAreas, documentErrorNameViolations, documentSurfaceViolations } from '@testkit/rules/publicSurface'
import { COLOR_LITERAL, lastStyleBlock, ruleBodyOf, ruleByPattern, ruleBySource, styleAfter } from '@testkit/rules/styleRules'

const treeOf = (files: Record<string, string>) => fakeTree({ src: files }).roots

// The removed names are put together here so this file does not spell them either.
const REMOVED_SETTING = ['after', 'review'].join('_')
const REMOVED_PHRASE = ['검수', '뒤', '진행'].join(' ')

describe('forbidden text judgments on small trees', () => {
  it('names a native dialog call in a source file with its line, and passes a tree without one', () => {
    const roots = treeOf({ 'a.ts': "const x = 1\nwindow.confirm('x')\n", 'b.vue': '<script setup>\nconst ok = 1\n</script>\n', 'c.css': "confirm('x')" })
    expect(codeFilesOf(roots.srcRoot)).toEqual(['a.ts', 'b.vue'])
    expect(nativeDialogViolations(roots.srcRoot)).toEqual(["a.ts:2  window.confirm('x')"])
    expect(nativeDialogViolations(treeOf({ 'a.ts': 'const x = 1\n' }).srcRoot)).toEqual([])
  })

  it('gives the client folders src, preview and tests, and names a removed setting or phrase with its file', () => {
    const { roots } = fakeTree({ src: { 'a.ts': `const x = '${REMOVED_SETTING}'\n`, 'b.ts': 'const y = 1\n' }, tests: { 'x.spec.ts': `// ${REMOVED_PHRASE}\n` } })
    expect(clientFolders(roots.srcRoot, roots.testsRoot)).toEqual([roots.srcRoot, resolve(roots.srcRoot, '..', 'preview'), roots.testsRoot])
    expect(removedNameViolations(clientFolders(roots.srcRoot, roots.testsRoot))).toEqual([`src/a.ts: ${REMOVED_SETTING}`, `tests/x.spec.ts: ${REMOVED_PHRASE}`])
    const clean = fakeTree({ src: { 'a.ts': 'const x = 1\n' }, tests: { 'x.spec.ts': 'const y = 2\n' } }).roots
    expect(removedNameViolations(clientFolders(clean.srcRoot, clean.testsRoot))).toEqual([])
  })

  it('names a product name written as code, and passes a name that only a comment or a markup comment writes', () => {
    const { srcRoot } = treeOf({ 'a.ts': "const n = 'FlowGate'\n", 'b.ts': '// FlowGate\n/* FlowGate */\nconst m = 1\n', 'c.html': '<!-- FlowGate -->\n<title>x</title>\n' })
    expect(productNameLiteralViolations(srcRoot, ['src/a.ts', 'src/b.ts', 'src/c.html'])).toEqual(['src/a.ts'])
    expect(productNameLiteralViolations(srcRoot, ['src/b.ts', 'src/c.html'])).toEqual([])
  })

  it('lists the ts files of one language folder of the app dictionaries', () => {
    const { srcRoot } = treeOf({ 'app/i18n/ko/a.ts': '1', 'app/i18n/ko/b.ts': '2', 'app/i18n/ko/data.json': '3', 'app/i18n/en/c.ts': '4' })
    expect(appDictionaryParts(srcRoot, 'ko').sort()).toEqual(['src/app/i18n/ko/a.ts', 'src/app/i18n/ko/b.ts'])
    expect(appDictionaryParts(srcRoot, 'en')).toEqual(['src/app/i18n/en/c.ts'])
  })

  it('names a slot list that misses its caller or its kind key and one that opens another window, and passes a clean slot list', () => {
    const base = 'features/designer/inspector'
    const ok = "openCardLineAction(x)\nconst line = { name: t(k('a')), nameKey: k('a') }\n"
    const { srcRoot } = treeOf({
      [`${base}/ExtraSlots.vue`]: 'openCardLineAction(x)\n',
      [`${base}/MismatchSlots.vue`]: "openCardLineAction(x)\nconst a = { name: t(k('a')) }\nconst b = { name: t(k('b')), nameKey: k('b') }\n",
      [`${base}/OkSlots.vue`]: ok,
      [`${base}/WindowSlots.vue`]: 'openCardLineAction(x)\nopenSlotWriteWindow(y)\n',
      [`${base}/NoCall.vue`]: 'const a = 1\n',
    })
    expect(slotLineKeyViolations(srcRoot, ['OkSlots.vue', 'MismatchSlots.vue', 'WindowSlots.vue', 'GoneSlots.vue'])).toEqual([
      'missing caller: GoneSlots.vue',
      'unexpected caller: ExtraSlots.vue',
      'MismatchSlots.vue: 2 line names but 1 kind keys',
      'WindowSlots.vue: opens a window without the kind key',
    ])
    const clean = treeOf({ [`${base}/OkSlots.vue`]: ok }).srcRoot
    expect(slotLineKeyViolations(clean, ['OkSlots.vue'])).toEqual([])
  })
})

describe('public surface judgments on small trees', () => {
  const DOCUMENT = {
    'features/document/index.ts': "export * from './api/qa'\nexport * from './documentError'\nexport * from './cardEditSession'\n",
    'features/document/api/qa.ts': 'export const qaList = 1\nexport const toQaItem = 2\n',
    'features/document/documentError.ts': 'export const documentErrorOf = 1\n',
    'features/document/cardEditSession.ts': 'export const editSession = 1\n',
  }

  it('lists the api areas as the ts files directly in the api folder', () => {
    const { srcRoot } = treeOf({ 'features/document/api/qa.ts': '1', 'features/document/api/review.ts': '2', 'features/document/api/nested/x.ts': '3', 'features/document/api/notes.md': '4' })
    expect(documentApiAreas(srcRoot)).toEqual(['qa', 'review'])
  })

  it('names an error file export that does not start with document, and passes names that do', () => {
    expect(documentErrorNameViolations(treeOf({ 'features/document/documentError.ts': 'export const documentErrorOf = 1\nexport const badName = 2\n' }).srcRoot)).toEqual(['documentError.ts: badName'])
    expect(documentErrorNameViolations(treeOf({ 'features/document/documentError.ts': 'export const documentErrorOf = 1\n' }).srcRoot)).toEqual([])
  })

  it('passes area exports that start with their area, also with established names, and names an export that the area prefix does not cover', () => {
    const { srcRoot } = treeOf({ 'features/document/api/qa.ts': 'export const qaList = 1\nexport const toQaItem = 2\nexport const helper = 3\n' })
    expect(areaPrefixViolations(srcRoot, 'qa', ['helper'])).toEqual([])
    expect(areaPrefixViolations(srcRoot, 'qa')).toEqual(['qa.ts: helper does not start with qa'])
  })

  it('passes a document index that re-exports every api file, the error file and the session, and names an export of its own', () => {
    expect(documentSurfaceViolations(treeOf(DOCUMENT).srcRoot, ['qaList'])).toEqual([])
    const own = { ...DOCUMENT, 'features/document/index.ts': `${DOCUMENT['features/document/index.ts']}export const own = 1\n` }
    expect(documentSurfaceViolations(treeOf(own).srcRoot)).toEqual(['unexpected: own'])
  })
})

describe('import reading and style judgments on small sources', () => {
  const TEXT = "import a from 'vue'\nimport type { T } from './t'\nimport './side'\nexport * from './all'\nconst lazy = () => import('./lazy')\n"

  it('reads the specifiers, the statements, the references and the dependencies of a text', () => {
    expect(importSpecifiers(TEXT)).toEqual(['vue', './t', './side'])
    expect(importStatements(TEXT)).toEqual(["import a from 'vue'", "import type { T } from './t'", "import './side'"])
    expect(importRefs(TEXT)).toEqual([
      { spec: 'vue', typeOnly: false }, { spec: './t', typeOnly: true }, { spec: './side', typeOnly: false }, { spec: './lazy', typeOnly: false },
    ])
    expect(moduleSpecifiers(TEXT)).toEqual(['vue', './t', './side', './lazy', './all'])
    expect(anyModuleSpecifiers(TEXT)).toEqual(['vue', './t', './side', './all'])
    expect(importSpecifiers('const a = 1\n')).toEqual([])
  })

  it('finds a rule by its escaped pattern with spaces collapsed, by a source pattern and by a prefix, and answers null for a missing rule', () => {
    expect(ruleByPattern('.a[x="1"]  {  color: red;\n  margin: 0; }', '.a[x="1"]')).toBe(' color: red; margin: 0; ')
    expect(ruleByPattern('.b { x: 1; }', '.zzz')).toBeNull()
    expect(ruleBySource('p.big {\n x: 1;\n}', 'p\\.big')).toBe('\n x: 1;\n')
    expect(ruleBySource('p.big { x: 1; }', 'q')).toBeNull()
    expect(ruleBodyOf('.pre ')('.pre .x { y: 2; }', '.x')).toBe(' y: 2; ')
    expect(ruleBodyOf('.pre ')('.x { y: 2; }', '.x')).toBeNull()
  })

  it('reads the part of a file after a style marker and its last style block, and tells a color literal from a variable', () => {
    const source = 'x<style>a</style><style scoped>b</style>'
    expect(styleAfter(source, '<style scoped>')).toBe('b</style>')
    expect(styleAfter(source)).toBe('>a</style>')
    expect(styleAfter(source, '<style', 2)).toBe(' scoped>b</style>')
    expect(styleAfter(source, '<style', 5)).toBe('')
    expect(lastStyleBlock('<style>a</style>\n<style>b</style>')).toBe('<style>b</style>')
    for (const literal of ['#fff', 'color: rgba(0, 0, 0, 1)', 'hsl(1 2% 3%)']) expect(COLOR_LITERAL.test(literal), literal).toBe(true)
    expect(COLOR_LITERAL.test('var(--fg2-line)')).toBe(false)
  })
})
