import { describe, expect, it } from 'vitest'
import {
  checkForbiddenCalls,
  checkImports,
  checkSizes,
  checkTitles,
  describeViolations,
  extractTitles,
} from '@testkit/rules/testTreeRules'
import { fakeTree } from '@testkit/rules/fakeTree'
import { scanCode } from '@testkit/rules/sourceFiles'

const source = (...lines: string[]) => `${lines.join('\n')}\n`
const declarations = (count: number) => Array.from({ length: count }, (_, n) => `it('case ${n}', () => {})`)
const filler = (count: number) => Array.from({ length: count }, () => '// filler')

describe('T6 size', () => {
  it('flags a spec with more than 400 lines', () => {
    const { roots } = fakeTree({ tests: { 'shared/long.spec.ts': source(...declarations(1), ...filler(400)) } })
    expect(describeViolations(checkSizes(roots))).toEqual(['T6 shared/long.spec.ts: 401 lines, the limit is 400'])
  })

  it('flags a spec with more than 30 test declarations', () => {
    const { roots } = fakeTree({ tests: { 'shared/many.spec.ts': source(...declarations(31)) } })
    expect(describeViolations(checkSizes(roots))).toEqual(['T6 shared/many.spec.ts: 31 test declarations, the limit is 30'])
  })

  it('accepts exactly 400 lines and 30 declarations, counting an it.each and a loop as one each', () => {
    const each = Array.from({ length: 29 }, (_, n) => `it.each([1, 2, 3])('case ${n} %s', () => {})`)
    const loop = "for (const name of ['a', 'b']) it(`loop ${name}`, () => {})"
    const { roots } = fakeTree({ tests: { 'shared/edge.spec.ts': source(...each, loop, ...filler(370)) } })
    expect(checkSizes(roots)).toEqual([])
  })
})

describe('T7 import', () => {
  it('flags file access, the rules folder, relative paths, other specs, unknown packages and preview in a behavior spec', () => {
    const { roots } = fakeTree({
      tests: {
        'shared/a.spec.ts': source(
          "import fs from 'node:fs'",
          "import { checkAll } from '@testkit/rules/testTreeRules'",
          "import helper from './helper'",
          "import other from '../other.spec'",
          "import lodash from 'lodash'",
          "import card from '@/../preview/Card.vue'",
          "import { it } from 'vitest'",
        ),
      },
    })
    const specifiers = checkImports(roots).map((item) => /import "([^"]+)"/.exec(item.message)?.[1])
    expect(specifiers).toEqual(['node:fs', '@testkit/rules/testTreeRules', './helper', '../other.spec', 'lodash', '@/../preview/Card.vue'])
  })

  it('lets an architecture spec use file, path and os modules and the rules folder, but not process modules', () => {
    const { roots } = fakeTree({
      tests: {
        'architecture/a.spec.ts': source(
          "import { readFileSync } from 'node:fs'",
          "import { join } from 'node:path'",
          "import { tmpdir } from 'node:os'",
          "import { checkAll } from '@testkit/rules/testTreeRules'",
          "import { execSync } from 'node:child_process'",
        ),
      },
    })
    expect(checkImports(roots).map((item) => /import "([^"]+)"/.exec(item.message)?.[1])).toEqual(['node:child_process'])
  })

  it('keeps file reading out of testkit and setup but allows data modules and the rules folder', () => {
    const { roots } = fakeTree({
      tests: {
        'testkit/seed/data.ts': source("import { readFileSync } from 'node:fs'", "import { createHash } from 'node:crypto'", "import zlib from 'node:zlib'"),
        'testkit/rules/files.ts': source("import { readFileSync } from 'node:fs'", "import { spawn } from 'node:child_process'"),
        'setup/hook.ts': source("import { check } from '@testkit/rules/testTreeRules'", "import page from './page?raw'"),
      },
    })
    expect(describeViolations(checkImports(roots)).map((line) => line.split(':')[0])).toEqual([
      'T7 setup/hook.ts', 'T7 setup/hook.ts', 'T7 testkit/seed/data.ts',
    ])
  })
})

const FORBIDDEN_CASES: [string, string][] = [
  ["vi.mock('@shared/api')", 'vi.mock and friends'],
  ["vi.hoisted(() => 1)", 'vi.mock and friends'],
  ['const value = wrapper.vm.count', 'wrapper.vm access'],
  ['await new Promise((resolve) => setTimeout(resolve, 5))', 'a real timer'],
  ['while (Date.now() < end) { work() }', 'a loop on the current time'],
  ['vi.useFakeTimers()', 'fake timers by hand'],
  ['vi.advanceTimersByTime(10)', 'fake timers by hand'],
  ['await vi.waitFor(() => ready())', 'direct waiting'],
  ['await expect.poll(() => ready()).toBe(true)', 'direct waiting'],
  ["vi.stubGlobal('x', 1)", 'replacing a global'],
  ["vi.stubEnv('A', 'b')", 'replacing a global'],
  ["Object.defineProperty(window, 'x', { value: 1 })", 'redefining a browser global'],
  ["Object.defineProperty(HTMLElement.prototype, 'x', { value: 1 })", 'redefining a browser global'],
  ['window.__flag = true', 'assigning a global'],
  ['navigator.clipboard = value', 'assigning a global'],
  ["window.location.href = '/login'", 'assigning a global'],
  ["location.href = '/login'", 'assigning a global'],
  ["globalThis['app'].state = {}", 'assigning a global'],
  ['window.counter += 1', 'assigning a global'],
  ['window.handler ||= noop', 'assigning a global'],
  ['self.onmessage = null', 'assigning a global'],
  ['console.warn = () => {}', 'assigning a global'],
  ["Object.assign(navigator, { clipboard: fake })", 'assigning a global'],
  ["Reflect.set(window, 'x', 1)", 'assigning a global'],
  ["vi.spyOn(console, 'log')", 'vi.spyOn'],
  ["it.skip('a', () => {})", 'skipped, only or todo tests'],
  ["it.only('a', () => {})", 'skipped, only or todo tests'],
  ["fit('a', () => {})", 'skipped, only or todo tests'],
  ["it.todo('a')", 'skipped, only or todo tests'],
  ['expect(value).toMatchSnapshot()', 'snapshots'],
  ['vi.setConfig({ testTimeout: 60000 })', 'a longer test time limit'],
  ["it('a', { timeout: 99999 }, () => {})", 'a longer test time limit'],
  ["const files = import.meta.glob('./*.ts')", 'import.meta.glob is for architecture specs only'],
]
// A call written inside the `${ }` of a template literal runs, so it is code and must be checked like any other.
const TEMPLATE_CASES: [string, string][] = [
  ["const s = `${vi.mock('x')}`", 'vi.mock and friends'],
  ["const s = `text ${vi.spyOn(console, 'log')} more text`", 'vi.spyOn'],
  ["const s = `outer ${`inner ${vi.useFakeTimers()}`}`", 'fake timers by hand'],
  ['const s = `${[1].map((n) => { setTimeout(() => {}, n) })}`', 'a real timer'],
  ["const s = `${'}'}${wrapper.vm.count}`", 'wrapper.vm access'],
]


describe('T8 forbidden-call', () => {
  it.each(FORBIDDEN_CASES)('flags %s', (line, message) => {
    const { roots } = fakeTree({ tests: { 'shared/a.spec.ts': source(line) } })
    const found = checkForbiddenCalls(roots)
    expect(found).toHaveLength(1)
    expect(found[0]!.message).toContain(message)
  })

  it.each(TEMPLATE_CASES)('flags a call inside a template substitution: %s', (line, message) => {
    const { roots } = fakeTree({ tests: { 'shared/a.spec.ts': source(line) } })
    const found = checkForbiddenCalls(roots)
    expect(found).toHaveLength(1)
    expect(found[0]!.message).toContain(message)
  })

  it('accepts forbidden words in the text of a template, in an escaped substitution and in strings inside a substitution', () => {
    const { roots } = fakeTree({
      tests: {
        'shared/a.spec.ts': source(
          "const a = `vi.mock('x') and setTimeout(f) and ${name} and wrapper.vm`",
          "const b = `escaped \\${vi.mock('x')} stays text`",
          "const c = `${items.map((item) => `${item.id}: it.skip`).join(', ')}`",
          "const d = `${'vi.spyOn('} and ${\"window.x = 1\"} and ${total / count}`",
        ),
      },
    })
    expect(describeViolations(checkForbiddenCalls(roots))).toEqual([])
  })

  it('accepts reading and comparing browser globals, and writing to objects that only look like them', () => {
    const { roots } = fakeTree({
      tests: {
        'shared/a.spec.ts': source(
          'const href = window.location.href',
          'expect(navigator.clipboard).toBe(clip)',
          'if (window.a === 1 || window.b == 2 || window.c >= 3 || window.d <= 4 || window.e != 5) work()',
          'const read = () => window.location.href',
          "const location = { href: '/a' }",
          "mine.location.href = '/b'",
          'state.window.x = 1',
          'wrapperWindow.x = 1',
          "localStorage.token = 'x'",
          "Object.assign(target, { clipboard: fake })",
          '// window.location.href = "/login" in a comment',
        ),
      },
    })
    expect(describeViolations(checkForbiddenCalls(roots))).toEqual([])
  })

  it('reports each assignment to a nested browser global once, with its line', () => {
    const { roots } = fakeTree({
      tests: { 'shared/a.spec.ts': source("const ok = 1", "window.location.href = '/login'", "navigator.clipboard = value") },
    })
    expect(describeViolations(checkForbiddenCalls(roots))).toEqual([
      'T8 shared/a.spec.ts: line 2: assigning a global: use the browser fakes or signedIn',
      'T8 shared/a.spec.ts: line 3: assigning a global: use the browser fakes or signedIn',
    ])
  })

  it('flags a raw import in a behavior spec', () => {
    const { roots } = fakeTree({ tests: { 'shared/a.spec.ts': source("import text from './page.html?raw'") } })
    expect(describeViolations(checkForbiddenCalls(roots))).toEqual(['T8 shared/a.spec.ts: line 1: ?raw import is for architecture specs only'])
  })

  it('accepts allowed code, and forbidden words in comments and strings', () => {
    const { roots } = fakeTree({
      tests: {
        'shared/a.spec.ts': source(
          'const handler = vi.fn()',
          'strip.fit()',
          "localStorage.setItem('key', 'value')",
          "// vi.mock('x') and setTimeout(f) in a comment",
          "const text = \"vi.spyOn(a, 'b') and wrapper.vm and window.x = 1\"",
          "const template = `it.skip('x') ${text}`",
          "it.fails('product bug: the list stays empty', () => {})",
          'const pattern = /vi.mock(/',
        ),
      },
    })
    expect(describeViolations(checkForbiddenCalls(roots))).toEqual([])
  })

  it('lets an architecture spec use import.meta.glob and raw imports', () => {
    const { roots } = fakeTree({
      tests: {
        'architecture/a.spec.ts': source("import text from './page.html?raw'", "const files = import.meta.glob('./*.ts')"),
      },
    })
    expect(checkForbiddenCalls(roots)).toEqual([])
  })
})

describe('T9 test-title', () => {
  it('flags Korean text, an internal id, a repeated title and an it.fails title without the prefix', () => {
    const { roots } = fakeTree({
      tests: {
        'shared/a.spec.ts': source(
          "it('한글 제목', () => {})",
          "it('covers CH0012 again', () => {})",
          "it('covers v02test.0096', () => {})",
          "it('covers F175-2', () => {})",
          "it('same title', () => {})",
          "it('same title', () => {})",
          "it.fails('plain title', () => {})",
          "it.each([1, 2])('한글 %s', () => {})",
        ),
      },
    })
    expect(describeViolations(checkTitles(roots)).map((line) => line.replace(/^T9 shared\/a.spec.ts: /, ''))).toEqual([
      'line 1: the title has Korean text',
      'line 2: the title has an internal id',
      'line 3: the title has an internal id',
      'line 4: the title has an internal id',
      'line 6: the title repeats line 5: "same title"',
      'line 7: an it.fails title must start with "product bug: "',
      'line 8: the title has Korean text',
    ])
  })

  it('flags Korean text and an internal id in the fixed part of a template title, however many substitutions it has', () => {
    const { roots } = fakeTree({
      tests: {
        'shared/a.spec.ts': source(
          'it(`한글 ${value}`, () => {})',
          'it(`covers CH0012 for ${value}`, () => {})',
          'it(`${first} 한글 ${second}`, () => {})',
          "it.each([1])(`한글 ${'%s'}`, () => {})",
          'it.fails(`plain ${name}`, () => {})',
          'describe(`한글 ${name}`, () => {})',
          'it(`${a}${b}`, () => {})',
        ),
      },
    })
    expect(describeViolations(checkTitles(roots)).map((line) => line.replace(/^T9 shared\/a.spec.ts: /, ''))).toEqual([
      'line 1: the title has Korean text',
      'line 2: the title has an internal id',
      'line 3: the title has Korean text',
      'line 4: the title has Korean text',
      'line 5: an it.fails title must start with "product bug: "',
      'line 6: the title has Korean text',
    ])
  })

  it('does not judge the substituted code of a template title, and accepts a product bug prefix before a substitution', () => {
    const { roots } = fakeTree({
      tests: {
        'shared/a.spec.ts': source(
          'it(`works for ${name} rows`, () => {})',
          "it(`rows ${labels['한글']} ready`, () => {})",
          'it(`${count} items in ${`a ${name}`}`, () => {})',
          'it.fails(`product bug: ${name} stays empty`, () => {})',
        ),
      },
    })
    expect(describeViolations(checkTitles(roots))).toEqual([])
  })

  it('reads the fixed parts of titles and steps over braces, strings and templates inside a substitution', () => {
    const text = "it(`a ${f(`b`, '}')} c`, () => {})\nit('plain', () => {})\nit(title, () => {})"
    const facts = extractTitles(text, scanCode(text).code).map(({ title, fixed }) => ({ title, fixed }))
    expect(facts).toEqual([
      { title: null, fixed: 'a \u0000 c' },
      { title: 'plain', fixed: 'plain' },
      { title: null, fixed: '' },
    ])
  })

  it('accepts English titles, computed titles, the same title in two files and a product bug title', () => {
    const { roots } = fakeTree({
      tests: {
        'shared/a.spec.ts': source(
          "describe('a group', () => {",
          "  it('works', () => {})",
          "  it.each([1, 2])('works for %s', () => {})",
          '  it(`works for ${name}`, () => {})',
          '  it(title, () => {})',
          "  it.fails('product bug: broken', () => {})",
          '})',
        ),
        'shared/b.spec.ts': source("it('works', () => {})"),
      },
    })
    expect(describeViolations(checkTitles(roots))).toEqual([])
  })
})

describe('scanCode on template literals', () => {
  it('blanks the text of a template and keeps the code in its substitutions, with the same length and lines', () => {
    const text = "const s = `a ${f(1)} b ${g('z')} c`\nnext()"
    const { code } = scanCode(text)
    expect(code).toEqual("const s = `  ${f(1)}   ${g(' ')}  `\nnext()")
    expect(code).toHaveLength(text.length)
  })

  it('keeps the lines of a template that spans several lines and goes on scanning after it', () => {
    const text = 'const s = `one\n${vi.mock(x)}\nthree`\nvi.spyOn(a, b)'
    const { code } = scanCode(text)
    expect(code.split('\n')).toHaveLength(text.split('\n').length)
    expect(code).toContain('vi.mock(x)')
    expect(code).toContain('vi.spyOn(a, b)')
    expect(code).not.toContain('one')
  })

  it('lists an import written inside a substitution, and stops at the end of text when a template is not closed', () => {
    const text = "const m = `${await import('./late')}`"
    expect(scanCode(text).imports.map((item) => item.specifier)).toEqual(['./late'])
    const open = 'const s = `abc ${f('
    expect(scanCode(open).code).toHaveLength(open.length)
  })
})
