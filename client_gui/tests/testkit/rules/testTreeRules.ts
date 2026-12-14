import { existsSync } from 'node:fs'
import { posix, resolve } from 'node:path'
import {
  isDirectory,
  lineCount,
  lineOf,
  listFiles,
  listFolders,
  readText,
  scanCode,
  type TreeRoots,
} from '@testkit/rules/sourceFiles'

// Judgments of the test tree rules T1 to T9. Each check takes the two roots, so it works on the real tree and on a
// small tree made by fakeTree. The file time rule is not here: the file time reporter in setup applies it while tests run.

export type RuleId = 'T1' | 'T2' | 'T3' | 'T4' | 'T5' | 'T6' | 'T7' | 'T8' | 'T9'

export interface Violation {
  rule: RuleId
  path: string
  message: string
}

export const MIRRORED_TOPS = ['app', 'components', 'core', 'features', 'login', 'shared'] as const
export const FIXED_TOPS = ['architecture', 'testkit', 'setup'] as const
export const ALLOWED_TOPS: readonly string[] = [...MIRRORED_TOPS, ...FIXED_TOPS]

export const LIMITS = { maxLines: 400, maxDeclarations: 30, maxFileSeconds: 20 } as const

type Place = 'behavior' | 'architecture' | 'rules' | 'testkit' | 'setup' | 'other'

const isMirroredTop = (top: string | undefined): boolean => (MIRRORED_TOPS as readonly string[]).includes(top ?? '')
const isSpecFile = (path: string): boolean => path.endsWith('.spec.ts')
const looksLikeSpec = (path: string): boolean => /\.(?:spec|test)\.[cm]?[jt]sx?$/.test(path)

function placeOf(relative: string): Place {
  const [top, second] = relative.split('/')
  if (isMirroredTop(top)) return 'behavior'
  if (top === 'architecture') return 'architecture'
  if (top === 'testkit') return second === 'rules' ? 'rules' : 'testkit'
  if (top === 'setup') return 'setup'
  return 'other'
}

const violation = (rule: RuleId, path: string, message: string): Violation => ({ rule, path, message })

const sourceNames = (srcDir: string): Set<string> => {
  const names = new Set<string>()
  for (const file of listFiles(srcDir)) {
    if (file.includes('/') || file.endsWith('.d.ts')) continue
    const match = /^(.+)\.(?:ts|tsx|vue)$/.exec(file)
    if (match) names.add(match[1]!)
  }
  return names
}

interface Folder {
  path: string
  /** A folder with the same path in `src`. */
  mirrors: boolean
  /** A folder named like a source file of its parent's `src` folder (the way an oversize spec is split). */
  split: boolean
}

function mirroredFolders(roots: TreeRoots): Folder[] {
  const folders: Folder[] = []
  for (const path of listFolders(roots.testsRoot)) {
    if (!isMirroredTop(path.split('/')[0]) || !path.includes('/')) continue
    const parent = posix.dirname(path)
    const mirrors = isDirectory(resolve(roots.srcRoot, path))
    const split = !mirrors && isDirectory(resolve(roots.srcRoot, parent)) && sourceNames(resolve(roots.srcRoot, parent)).has(posix.basename(path))
    folders.push({ path, mirrors, split })
  }
  return folders
}

function specFiles(roots: TreeRoots): string[] {
  return listFiles(roots.testsRoot).filter((file) => {
    const place = placeOf(file)
    return (place === 'behavior' || place === 'architecture') && isSpecFile(file)
  })
}

// ---------------------------------------------------------------- T1 top-folder

/** T1: only the nine allowed folders sit directly under tests/, and no file does. */
export function checkTopFolders(roots: TreeRoots): Violation[] {
  const found: Violation[] = []
  const seen = new Set<string>()
  for (const file of listFiles(roots.testsRoot)) {
    const [first] = file.split('/')
    if (!file.includes('/')) {
      found.push(violation('T1', file, 'a file sits directly under tests/'))
    } else if (!ALLOWED_TOPS.includes(first!) && !seen.has(first!)) {
      seen.add(first!)
      found.push(violation('T1', first!, `"${first}" is not one of the allowed folders: ${ALLOWED_TOPS.join(', ')}`))
    }
  }
  return found
}

// ---------------------------------------------------------------- T2 mirror

/** T2: a folder under the six source tops has a source folder of the same path, or is a split folder. */
export function checkMirror(roots: TreeRoots): Violation[] {
  return mirroredFolders(roots)
    .filter((folder) => !folder.mirrors && !folder.split)
    .map((folder) => violation('T2', folder.path, 'no folder of this path in src, and not named like a source file of its parent folder'))
}

// ---------------------------------------------------------------- T3 file-kind

/** T3: only spec files under the source tops and architecture, and no spec under testkit and setup. */
export function checkFileKinds(roots: TreeRoots): Violation[] {
  const found: Violation[] = []
  for (const file of listFiles(roots.testsRoot)) {
    const place = placeOf(file)
    if ((place === 'behavior' || place === 'architecture') && !isSpecFile(file)) {
      found.push(violation('T3', file, 'only .spec.ts files belong here'))
    } else if ((place === 'testkit' || place === 'rules' || place === 'setup') && looksLikeSpec(file)) {
      found.push(violation('T3', file, 'testkit and setup hold no specs'))
    }
  }
  return found
}

// ---------------------------------------------------------------- T4 name

const NAME_FORM = /^[A-Za-z][A-Za-z0-9]*$/

/** Problems with a file or split folder name without its `.spec.ts` ending; an empty list means the name is fine. */
export function nameProblems(stem: string): string[] {
  const problems: string[] = []
  if (!NAME_FORM.test(stem)) {
    problems.push('must be one letter followed by letters and digits only')
    return problems
  }
  if (/\d{3,}/.test(stem)) problems.push('contains a run of three or more digits')
  const words = stem.replace(/([a-z0-9])([A-Z])/g, '$1 $2').split(' ')
  for (const word of words) {
    if (/^[A-Za-z]\d{2,}$/.test(word)) problems.push(`"${word}" reads as a number tag`)
    if (/^part\d*$/i.test(word)) problems.push(`"${word}" is a part marker`)
  }
  return problems
}

/** T4: file names and split folder names have the right form and carry no number or part marker. */
export function checkNames(roots: TreeRoots): Violation[] {
  const found: Violation[] = []
  for (const file of specFiles(roots)) {
    const stem = posix.basename(file).slice(0, -'.spec.ts'.length)
    const problems = nameProblems(stem)
    if (problems.length > 0) found.push(violation('T4', file, `file name ${problems.join('; ')}`))
  }
  for (const folder of mirroredFolders(roots)) {
    if (folder.mirrors) continue
    const problems = nameProblems(posix.basename(folder.path))
    if (problems.length > 0) found.push(violation('T4', folder.path, `folder name ${problems.join('; ')}`))
  }
  return found
}

// ---------------------------------------------------------------- T5 split-leftover

/** T5: a spec and a split folder named like it must not exist side by side. */
export function checkSplitLeftovers(roots: TreeRoots): Violation[] {
  const found: Violation[] = []
  for (const folder of mirroredFolders(roots)) {
    if (!folder.split) continue
    const original = `${folder.path}.spec.ts`
    if (existsSync(resolve(roots.testsRoot, original))) {
      found.push(violation('T5', original, `the original is still there next to the split folder ${folder.path}/`))
    }
  }
  return found
}

// ---------------------------------------------------------------- T6 size

const DECLARATION = /(?<![.\w$])(?:it|test)(?:\s*\.\s*(?:each|fails|concurrent|sequential|skip|only|todo|runIf|skipIf|for))*\s*[(`]/g

/** The number of test declarations: one per `it`/`test`, per `it.each`, and per `it` inside a loop. */
export function countDeclarations(code: string): number {
  return (code.match(DECLARATION) ?? []).length
}

/** T6: at most 400 lines and 30 test declarations per spec file. */
export function checkSizes(roots: TreeRoots): Violation[] {
  const found: Violation[] = []
  for (const file of specFiles(roots)) {
    const text = readText(resolve(roots.testsRoot, file))
    const lines = lineCount(text)
    const declarations = countDeclarations(scanCode(text).code)
    if (lines > LIMITS.maxLines) found.push(violation('T6', file, `${lines} lines, the limit is ${LIMITS.maxLines}`))
    if (declarations > LIMITS.maxDeclarations) {
      found.push(violation('T6', file, `${declarations} test declarations, the limit is ${LIMITS.maxDeclarations}`))
    }
  }
  return found
}

// ---------------------------------------------------------------- T7 import

const BEHAVIOR_IMPORTS = [
  /^@\//, /^@shared\//, /^@testkit\/(?!rules\/)/, /^vitest$/, /^@vue\/test-utils$/, /^vue$/, /^pinia$/, /^vue-router$/, /^vue-i18n$/,
]
const ARCHITECTURE_IMPORTS = [...BEHAVIOR_IMPORTS, /^@testkit\/rules\//, /^node:(?:fs|fs\/promises|path|os)$/]
const FILE_READING_MODULES = /^(?:node:)?(?:fs|fs\/promises|child_process)$/

function importProblem(place: Place, specifier: string): string | null {
  if (/^\.{1,2}(?:\/|$)/.test(specifier)) return 'relative imports are not allowed'
  if (/(?:^|\/)preview(?:\/|$)/.test(specifier)) return 'preview/ is not importable'
  if (/\.spec(?:\.[cm]?[jt]sx?)?$/.test(specifier)) return 'a spec must not import another spec'
  if (place === 'behavior') return BEHAVIOR_IMPORTS.some((pattern) => pattern.test(specifier)) ? null : 'not on the list of imports for behavior specs'
  if (place === 'architecture') return ARCHITECTURE_IMPORTS.some((pattern) => pattern.test(specifier)) ? null : 'not on the list of imports for architecture specs'
  if (place === 'testkit' || place === 'setup') {
    if (FILE_READING_MODULES.test(specifier) || specifier.endsWith('?raw')) return 'file reading and process modules are for testkit/rules only'
    if (specifier.startsWith('@testkit/rules/')) return 'testkit/rules is for architecture specs only'
  }
  return null
}

/** T7: each place imports only what it is allowed to (see the boundary table in TESTING.md). */
export function checkImports(roots: TreeRoots): Violation[] {
  const found: Violation[] = []
  for (const file of listFiles(roots.testsRoot)) {
    const place = placeOf(file)
    if (place === 'other' || !/\.(?:ts|vue)$/.test(file)) continue
    const text = readText(resolve(roots.testsRoot, file))
    for (const { specifier, index } of scanCode(text).imports) {
      const problem = importProblem(place, specifier)
      if (problem) found.push(violation('T7', file, `line ${lineOf(text, index)}: import "${specifier}": ${problem}`))
    }
  }
  return found
}

// ---------------------------------------------------------------- T8 forbidden-call

interface Pattern {
  pattern: RegExp
  message: string
  /** Only for specs under the source tops (architecture specs may use it). */
  behaviorOnly?: boolean
}

// The browser globals a spec must not write to. A local variable with one of these names is also caught: rename it.
const BROWSER_GLOBALS = '(?:window|globalThis|global|self|navigator|location|history|screen|performance|crypto|console)'
const ASSIGN_OPERATOR = '(?:\\*\\*|<<|>>>?|&&|\\|\\||\\?\\?|[-+*/%&|^])?'
// A member chain of any depth that starts at one of those globals and is the target of `=` or `+=`, `||=`, and so on:
// `window.x = 1`, `window.location.href = '/login'`, `navigator.clipboard = fake`, `globalThis['a'].b += 1`.
// `==`, `===`, `>=`, `<=`, `!=` and `=>` are not assignments.
const GLOBAL_ASSIGNMENT = new RegExp(
  `(?<![.\\w$])${BROWSER_GLOBALS}(?:\\s*\\.\\s*[A-Za-z_$][\\w$]*|\\s*\\[[^\\]]+\\])+\\s*${ASSIGN_OPERATOR}=(?![=>])`,
  'g',
)
// `Object.assign(navigator, ...)` and `Reflect.set(window, ...)` write to a global just as well.
const GLOBAL_MUTATION_CALL = new RegExp(`\\b(?:Object\\s*\\.\\s*assign|Reflect\\s*\\.\\s*set)\\s*\\(\\s*${BROWSER_GLOBALS}\\b`, 'g')

const FORBIDDEN: Pattern[] = [
  { pattern: /\bvi\s*\.\s*(?:mock|doMock|unmock|doUnmock|hoisted)\s*\(/g, message: 'vi.mock and friends: use apiFake, the browser fakes or a mount stub' },
  { pattern: /\.vm\b/g, message: 'wrapper.vm access: use the screen, emitted events, or exposed()' },
  { pattern: /\b(?:setTimeout|setInterval|setImmediate)\s*\(/g, message: 'a real timer: use fakeClock, settle or waitUntil' },
  { pattern: /\bwhile\s*\([^)]*(?:Date\.now|performance\.now)/g, message: 'a loop on the current time: use fakeClock or waitUntil' },
  {
    pattern: /\bvi\s*\.\s*(?:useFakeTimers|useRealTimers|setSystemTime|getMockedSystemTime|getRealSystemTime|isFakeTimers|advanceTimers\w*|runAllTimers\w*|runOnlyPendingTimers\w*|runAllTicks|runAllImmediates|getTimerCount|clearAllTimers)\s*\(/g,
    message: 'fake timers by hand: use fakeClock',
  },
  { pattern: /\bvi\s*\.\s*(?:waitFor|waitUntil)\s*\(|\bexpect\s*\.\s*poll\s*\(/g, message: 'direct waiting: use waitUntil' },
  { pattern: /\bvi\s*\.\s*(?:stubGlobal|stubEnv)\s*\(/g, message: 'replacing a global: use the browser fakes' },
  { pattern: /\bObject\s*\.\s*defineProperty\s*\(\s*(?:window|globalThis|global|self|document|navigator|location|[\w$.]*\bprototype)\b/g, message: 'redefining a browser global or prototype property: use the browser fakes' },
  { pattern: GLOBAL_ASSIGNMENT, message: 'assigning a global: use the browser fakes or signedIn' },
  { pattern: GLOBAL_MUTATION_CALL, message: 'assigning a global: use the browser fakes or signedIn' },
  { pattern: /\bvi\s*\.\s*spyOn\s*\(/g, message: 'vi.spyOn: use apiFake records, consoleCapture, fakeClock, fixedRandom or downloadCapture' },
  { pattern: /\b(?:it|test|describe|suite)\s*\.\s*(?:skip|only|todo|skipIf)\b|(?<![.\w$])(?:xit|xtest|xdescribe|fit|fdescribe)\s*\(/g, message: 'skipped, only or todo tests' },
  { pattern: /\.(?:toMatchSnapshot|toMatchInlineSnapshot|toMatchFileSnapshot|toThrowErrorMatchingSnapshot|toThrowErrorMatchingInlineSnapshot)\s*\(/g, message: 'snapshots: assert the values' },
  { pattern: /\bvi\s*\.\s*setConfig\s*\(|\b(?:it|test)(?:\s*\.\s*\w+)*\s*\(\s*(?:'[^']*'|"[^"]*"|`[^`]*`)\s*,\s*\{[^}]*\btimeout\b/g, message: 'a longer test time limit' },
  { pattern: /\bimport\s*\.\s*meta\s*\.\s*glob\b/g, message: 'import.meta.glob is for architecture specs only', behaviorOnly: true },
]

/** T8: the forbidden ways of writing a spec (design table "Forbidden and replaced"). */
export function checkForbiddenCalls(roots: TreeRoots): Violation[] {
  const found: Violation[] = []
  for (const file of specFiles(roots)) {
    const place = placeOf(file)
    const text = readText(resolve(roots.testsRoot, file))
    const { code, imports } = scanCode(text)
    for (const { pattern, message, behaviorOnly } of FORBIDDEN) {
      if (behaviorOnly && place !== 'behavior') continue
      for (const match of code.matchAll(new RegExp(pattern.source, 'g'))) {
        found.push(violation('T8', file, `line ${lineOf(text, match.index ?? 0)}: ${message}`))
      }
    }
    if (place === 'behavior') {
      for (const { specifier, index } of imports) {
        if (specifier.endsWith('?raw')) found.push(violation('T8', file, `line ${lineOf(text, index)}: ?raw import is for architecture specs only`))
      }
    }
  }
  return found
}

// ---------------------------------------------------------------- T9 test-title

const HANGUL = /[ᄀ-ᇿ㄰-㆏가-힯]/
const INTERNAL_ID = /\bflowgate\.(?:v02\w*|default)\.\d{4}(?:\.\d{4}-[A-Z]+)?\b|\b(?:NR|CH|TR|T|D|R)\s?\d{4}\b|\bT#\d+\b|\bgroup\s+\d{4}\b|\bv02(?:test|gui)?\.\d{4}\b|\bF\d{2,}-\d+\b/
const TITLE_CALL = /(?<![.\w$])(it|test|describe|suite)((?:\s*\.\s*[A-Za-z]+)*)\s*([(`])/g

export interface TitleFact {
  index: number
  kind: 'test' | 'suite'
  fails: boolean
  /** The whole title of a literal title, or null when it is computed or a template with a `${ }` substitution. */
  title: string | null
  /**
   * The text of the title that is known without running it: the whole title of a literal, the pieces of a template between
   * its substitutions (joined by a NUL character), and an empty text for a title that is only a variable or a call.
   */
  fixed: string
}

interface QuotedText {
  /** Where the closing quote is, or the end of the text when the quote is never closed. */
  end: number
  pieces: string[]
  substituted: boolean
}

/** Reads a quoted title that starts at `start`; in a template literal the `${ }` substitutions are stepped over and left out of `pieces`. */
function readQuoted(text: string, start: number): QuotedText {
  const quote = text[start]!
  const pieces: string[] = []
  let current = ''
  let substituted = false
  let i = start + 1
  while (i < text.length && text[i] !== quote) {
    if (text[i] === '\\') {
      current += text.slice(i, i + 2)
      i += 2
    } else if (quote === '`' && text[i] === '$' && text[i + 1] === '{') {
      substituted = true
      pieces.push(current)
      current = ''
      i = skipSubstitution(text, i + 2)
    } else {
      current += text[i]
      i += 1
    }
  }
  pieces.push(current)
  return { end: i, pieces, substituted }
}

/** The position after the `}` that closes a substitution whose code starts at `from`; nested braces, strings and templates are stepped over. */
function skipSubstitution(text: string, from: number): number {
  let depth = 1
  let i = from
  while (i < text.length && depth > 0) {
    const char = text[i]!
    if (char === "'" || char === '"' || char === '`') {
      i = readQuoted(text, i).end + 1
      continue
    }
    if (char === '{') depth += 1
    else if (char === '}') depth -= 1
    i += 1
  }
  return i
}

function skipGroup(code: string, from: number, opening: string): number {
  if (opening === '`') {
    const close = code.indexOf('`', from)
    return close === -1 ? code.length : close + 1
  }
  let depth = 1
  let i = from
  while (i < code.length && depth > 0) {
    if (code[i] === '(') depth += 1
    else if (code[i] === ')') depth -= 1
    i += 1
  }
  return i
}

/** The titles of `it`, `test`, `describe` and `suite` calls, including `.each` forms. */
export function extractTitles(text: string, code: string): TitleFact[] {
  const facts: TitleFact[] = []
  for (const match of code.matchAll(new RegExp(TITLE_CALL.source, 'g'))) {
    const modifiers = (match[2] ?? '').split('.').map((word) => word.trim()).filter(Boolean)
    let cursor = (match.index ?? 0) + match[0].length
    if (modifiers.includes('each')) {
      cursor = skipGroup(code, cursor, match[3]!)
      while (/\s/.test(code[cursor] ?? '')) cursor += 1
      if (code[cursor] !== '(') continue
      cursor += 1
    }
    while (/\s/.test(text[cursor] ?? '')) cursor += 1
    const quote = text[cursor]
    const kind = match[1] === 'describe' || match[1] === 'suite' ? 'suite' : 'test'
    const fails = modifiers.includes('fails')
    if (quote !== "'" && quote !== '"' && quote !== '`') {
      facts.push({ index: cursor, kind, fails, title: null, fixed: '' })
      continue
    }
    const { pieces, substituted } = readQuoted(text, cursor)
    facts.push({ index: cursor, kind, fails, title: substituted ? null : pieces[0]!, fixed: pieces.join('\u0000') })
  }
  return facts
}

/** T9: titles have no Korean text and no internal ids, are unique within a file, and `it.fails` titles start with "product bug: ". */
export function checkTitles(roots: TreeRoots): Violation[] {
  const found: Violation[] = []
  for (const file of specFiles(roots)) {
    const text = readText(resolve(roots.testsRoot, file))
    const seen = new Map<string, number>()
    for (const fact of extractTitles(text, scanCode(text).code)) {
      const line = lineOf(text, fact.index)
      const title = fact.title
      if (HANGUL.test(fact.fixed)) found.push(violation('T9', file, `line ${line}: the title has Korean text`))
      if (INTERNAL_ID.test(fact.fixed)) found.push(violation('T9', file, `line ${line}: the title has an internal id`))
      if (fact.kind !== 'test') continue
      if (title !== null) {
        if (seen.has(title)) found.push(violation('T9', file, `line ${line}: the title repeats line ${seen.get(title)}: "${title}"`))
        else seen.set(title, line)
      }
      if (fact.fails && !fact.fixed.startsWith('product bug: ')) {
        found.push(violation('T9', file, `line ${line}: an it.fails title must start with "product bug: "`))
      }
    }
  }
  return found
}

// ----------------------------------------------------------------

export const RULE_CHECKS: Record<RuleId, (roots: TreeRoots) => Violation[]> = {
  T1: checkTopFolders,
  T2: checkMirror,
  T3: checkFileKinds,
  T4: checkNames,
  T5: checkSplitLeftovers,
  T6: checkSizes,
  T7: checkImports,
  T8: checkForbiddenCalls,
  T9: checkTitles,
}

/** Every rule T1 to T9 over one tree. */
export function checkAll(roots: TreeRoots): Violation[] {
  return (Object.keys(RULE_CHECKS) as RuleId[]).flatMap((rule) => RULE_CHECKS[rule](roots))
}

/** One readable line per violation, for assertions: an empty list means the tree is clean. */
export function describeViolations(violations: Violation[]): string[] {
  return violations.map((item) => `${item.rule} ${item.path}: ${item.message}`)
}
