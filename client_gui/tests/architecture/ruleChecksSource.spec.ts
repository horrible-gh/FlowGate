import { describe, expect, it } from 'vitest'
import { commandList, centerImportViolations, headerWidthViolations, shortcutViolations, storageWriteViolations, themeTokenViolations, topMenuViolations } from '@testkit/rules/designerRules'
import { centerKeyViolations } from '@testkit/rules/designerDictionary'
import { keyParityViolations, literalKeyViolations, parameterParityViolations, quotedList } from '@testkit/rules/dictionaryRules'
import { fakeTree } from '@testkit/rules/fakeTree'
import type { SourceFile } from '@testkit/rules/folderRules'
import { areaPrefixViolations, documentSurfaceViolations, runtimeExports } from '@testkit/rules/publicSurface'
import { blockFrom, ruleBodyOf, ruleFromSelector, ruleViolations, tallSelectorViolations, textExpectationViolations } from '@testkit/rules/styleRules'

const file = (text: string, path = 'a.ts'): SourceFile => ({ path, text })
const catalogs = (ko: object, en: object, ja: object) => ({ ko, en, ja })

describe('public surface rules on small trees', () => {
  it('reads the runtime exports of a module, follows star exports and leaves out types and names two sources bring in', () => {
    const { roots } = fakeTree({
      src: {
        'index.ts': "export { default as Panel } from './Panel.vue'\nexport type { T } from './t'\nexport * from './a'\nexport * from './b'\nexport const own = 1\n",
        'a.ts': 'export const one = 1\nexport const same = 1\nexport type X = string\n',
        'b.ts': 'export const two = 2\nexport const same = 1\n',
        'Panel.vue': '<template><p /></template>\n',
      },
    })
    expect(runtimeExports(roots.srcRoot, 'index.ts')).toEqual(['Panel', 'one', 'own', 'two'])
  })

  it('names an area export without its area prefix and a missing established name', () => {
    const { roots } = fakeTree({ src: { 'features/document/api/qa.ts': 'export const qaList = 1\nexport const toQaItem = 2\nexport const badName = 3\n' } })
    expect(areaPrefixViolations(roots.srcRoot, 'qa')).toEqual(['qa.ts: badName does not start with qa'])
    expect(areaPrefixViolations(roots.srcRoot, 'qa', ['badName', 'gone'])).toEqual(['qa.ts: missing established name gone'])
  })

  it('names what the document index does not re-export and a required name that is missing', () => {
    const { roots } = fakeTree({
      src: {
        'features/document/index.ts': "export * from './api/qa'\nexport * from './documentError'\n",
        'features/document/api/qa.ts': 'export const qaList = 1\n',
        'features/document/documentError.ts': 'export const documentErrorOf = 1\n',
        'features/document/cardEditSession.ts': 'export const editSession = 1\n',
      },
    })
    expect(documentSurfaceViolations(roots.srcRoot)).toEqual(['missing: editSession'])
    expect(documentSurfaceViolations(roots.srcRoot, ['documentRead'])).toEqual(['missing: editSession', 'missing: documentRead'])
  })
})

describe('dictionary rules on small catalogs', () => {
  it('names a key a language lacks and a key only that language has', () => {
    expect(keyParityViolations(catalogs({ a: { b: 'x' } }, { a: { b: 'x' } }, { a: { c: 'y' } }))).toEqual(['ja lacks a.b', 'ja has a.c, ko does not'])
    expect(keyParityViolations(catalogs({ a: { b: 'x' } }, { a: { b: 'x' } }, { a: { b: 'x' } }))).toEqual([])
  })

  it('names a key whose named parameters differ from the Korean text', () => {
    expect(parameterParityViolations(catalogs({ a: { b: 'x {n}' } }, { a: { b: 'x {m}' } }, { a: { b: 'x {n}' } }))).toEqual(['en a.b: parameters differ from ko'])
  })

  it('names a quoted key the dictionary does not have and reads a quoted list', () => {
    const known = new Set(['gui.x.ok'])
    expect(literalKeyViolations([file("t('gui.x.ok'); t('gui.x.gone')")], /['`](gui\.x\.[a-z_.]+)['`]/, known)).toEqual(['a.ts: gui.x.gone'])
    expect(quotedList("const NAMES: string[] = [\n  'a_b', 'c',\n]\n", 'NAMES')).toEqual(['a_b', 'c'])
    expect(quotedList('const OTHER = []', 'NAMES')).toEqual([])
  })

  it('names a removed center key that came back', () => {
    const messages = { designer: { center: { empty_graph: 'x', edge: { locked: '1', remove: '2' } }, shell: {} } }
    expect(centerKeyViolations(messages)).toContain('designer.center: must not have empty_graph')
  })
})

describe('style rules on small sources', () => {
  const css = '.a { color: red; }\n.b { margin: 0; }\n@media (max-width: 1px) { .c { x: 1; } }\n'

  it('names a rule that is missing, a value it lacks and a value it must not have', () => {
    expect(ruleViolations('s', css, ruleFromSelector, [{ selector: '.a', has: ['color: red'], lacks: ['margin'] }])).toEqual([])
    expect(ruleViolations('s', css, ruleFromSelector, [{ selector: '.a', has: ['color: blue'], lacks: ['red'] }])).toEqual(['s: .a lacks color: blue', 's: .a has red'])
    expect(ruleViolations('s', css, ruleBodyOf(''), [{ selector: '.zzz', has: ['x'] }])).toEqual(['s: no rule for .zzz'])
  })

  it('counts a pattern and names a missing or an unwanted text', () => {
    expect(textExpectationViolations('s', 'aXbXc', { has: ['b'], lacks: ['q'], counts: [{ pattern: /X/, times: 2 }] })).toEqual([])
    expect(textExpectationViolations('s', 'aXb', { has: ['q'], lacks: ['b'], counts: [{ pattern: /X/, times: 2 }] }))
      .toEqual(['s: lacks q', 's: has b', 's: /X/ found 1 times, expected 2'])
  })

  it('finds a block with nested braces and names a selector that is 44px high without being allowed', () => {
    expect(blockFrom(css, '@media (max-width: 1px)')).toBe('@media (max-width: 1px) { .c { x: 1; } }')
    expect(blockFrom(css, '@media (nope)')).toBeNull()
    expect(tallSelectorViolations('s', '.ok,\n.bad {\n  min-height: 44px; }', /\.ok$/)).toEqual(['s: .bad is 44px high'])
    expect(tallSelectorViolations('s', '.ok { color: red; }', /\.ok$/)).toEqual(['s: no rule sets min-height: 44px'])
  })
})

describe('designer rules on small sources', () => {
  it('reads an exported list and the lists it spreads', () => {
    const text = "export const A: readonly X[] = Object.freeze(['a.b', 'c.d'])\nexport const B = Object.freeze([...A, 'e.f'])\n"
    expect(commandList(text, 'A')).toEqual(['a.b', 'c.d'])
    expect(commandList(text, 'B')).toEqual(['a.b', 'c.d', 'e.f'])
    expect(commandList(text, 'MISSING')).toEqual([])
  })

  it('names a center import that is not allowed and a relative import that leaves the folder', () => {
    const files = [
      file("import a from '@vue-flow/core'\nimport b from 'vue'\n", 'canvas/X.vue'),
      file("import c from '@vue-flow/core'\n", 'graph/y.ts'),
      file("import q from '../other'\n", 'z.ts'),
    ]
    expect(centerImportViolations(files)).toEqual(["graph/y.ts: import '@vue-flow/core' is not on the allowed list", "z.ts: import '../other' leaves the center folder"])
  })

  it('names a shortcut, a storage write outside the header and a menu that offers save or AI commands', () => {
    expect(shortcutViolations([file('if (event.ctrlKey) run()')])).toHaveLength(1)
    expect(shortcutViolations([file('if (event.key === "Enter") run()')])).toEqual([])
    expect(storageWriteViolations([file("localStorage.setItem('k', v)", 'x.ts')], 'h.ts', [])).toEqual(["x.ts: storage write unexpected: setItem('k', v)"])
    const model = { DESIGNER_MENUS: [{ key: 'file', entries: [{ kind: 'command', command: 'file.save' }, { kind: 'command', command: 'ai.ask' }] }] }
    expect(topMenuViolations(model, '')).toEqual(expect.arrayContaining(['menu command file.save', 'menu command ai.ask']))
  })

  it('names a header that lost its content width or hides labels with display none', () => {
    expect(headerWidthViolations('nothing')).toContain('the header grid no longer keeps the side groups at content width')
    expect(headerWidthViolations('@media (max-width: 1199px) { .x { display: none } }')).toContain('the narrow rule hides something with display: none')
  })

  it('names a theme variable the theme does not define', () => {
    expect(themeTokenViolations('a { color: var(--fg2-a); border: var(--fg2-b) }', ':root { --fg2-a: red; }')).toEqual(['--fg2-b is not defined by the theme'])
    expect(themeTokenViolations('a { color: red }', ':root { --fg2-a: red; }')).toEqual(['no theme variable is used'])
  })
})
