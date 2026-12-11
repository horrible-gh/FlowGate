import { existsSync, readdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { importSpecifiers } from '@testkit/rules/importScan'
import { isDirectory, listFiles, readText } from '@testkit/rules/sourceFiles'

// Judgments over the files of one `src` folder: what it holds, what it imports and which words its text must not carry.
// Every function takes the `src` root, so it runs on the real `client_gui/src` and on a small tree made by fakeTree.
// Each function answers a list of lines, one per violation; an empty list means the rule holds.

export interface SourceFile {
  /** Path relative to the folder that was read, with `/`. */
  path: string
  text: string
}

const CODE_FILES = /\.(?:ts|vue)$/

/** The files of `folder` (under `srcRoot`) with their text. Hidden files are left out. */
export function readFolder(srcRoot: string, folder: string, options: { recursive?: boolean; extensions?: RegExp } = {}): SourceFile[] {
  const { recursive = true, extensions = CODE_FILES } = options
  const dir = resolve(srcRoot, folder)
  return listFiles(dir)
    .filter((path) => (recursive || !path.includes('/')) && extensions.test(path))
    .map((path) => ({ path, text: readText(resolve(dir, path)) }))
}

/** The named files, given as paths from `srcRoot`; the result keeps those paths. A missing file throws. */
export function readFiles(srcRoot: string, paths: readonly string[]): SourceFile[] {
  return paths.map((path) => ({ path, text: readText(resolve(srcRoot, path)) }))
}

export const readSource = (srcRoot: string, path: string): string => readText(resolve(srcRoot, path))

/** The text of a file that is not under src, given from the folder above src (`package.json`, `index.html`). */
export const readClientFile = (srcRoot: string, path: string): string => readText(resolve(srcRoot, '..', path))

export const sourceExists = (srcRoot: string, path: string): boolean => existsSync(resolve(srcRoot, path))

// ---------------------------------------------------------------- what a folder holds

/** Every file under `folder`, as paths relative to it, sorted. Hidden files are left out. */
export const filesUnder = (srcRoot: string, folder: string): string[] => listFiles(resolve(srcRoot, folder))

/** The names directly in `folder`, folders included, sorted. */
export const directEntries = (srcRoot: string, folder: string): string[] => readdirSync(resolve(srcRoot, folder)).sort()

/** The names of the files directly in `folder`, sorted. */
export const directFiles = (srcRoot: string, folder: string): string[] =>
  directEntries(srcRoot, folder).filter((name) => !isDirectory(resolve(srcRoot, folder, name)))

function counts(items: readonly string[]): Map<string, number> {
  const found = new Map<string, number>()
  for (const item of items) found.set(item, (found.get(item) ?? 0) + 1)
  return found
}

/** The two lists as multisets: what `expected` has and `actual` lacks, and what `actual` has beyond `expected`. */
export function listDifference(actual: readonly string[], expected: readonly string[]): string[] {
  const have = counts(actual)
  const want = counts(expected)
  const out: string[] = []
  for (const [item, count] of [...want].sort()) {
    const missing = count - (have.get(item) ?? 0)
    for (let i = 0; i < missing; i += 1) out.push(`missing: ${item}`)
  }
  for (const [item, count] of [...have].sort()) {
    const extra = count - (want.get(item) ?? 0)
    for (let i = 0; i < extra; i += 1) out.push(`unexpected: ${item}`)
  }
  return out
}

/**
 * Splits violation lines into those a known product bug explains and all the others. A spec keeps the known part in an
 * `it.fails` and holds the others to an empty list in a plain `it`, so one known bug cannot hide another rule.
 * `known` is either a pattern (every line it matches is known) or the exact lines of the known bug: each listed line explains
 * one line of the same text and nothing else, so a new violation of the same kind is not explained and stays in `rest`.
 */
export function splitViolations(lines: readonly string[], known: RegExp | readonly string[]): { known: string[]; rest: string[] } {
  if (known instanceof RegExp) {
    const pattern = plain(known)
    return { known: lines.filter((line) => pattern.test(line)), rest: lines.filter((line) => !pattern.test(line)) }
  }
  const unused = counts(known)
  const explained: string[] = []
  const rest: string[] = []
  for (const line of lines) {
    const left = unused.get(line) ?? 0
    if (left > 0) {
      unused.set(line, left - 1)
      explained.push(line)
    } else {
      rest.push(line)
    }
  }
  return { known: explained, rest }
}

/** The ending of a line that `importViolations` writes for an import outside its allowed list, and for a forbidden one. */
export const NOT_ALLOWED = 'is not on the allowed list'
export const FORBIDDEN = 'is forbidden here'

/**
 * The exact lines of the imports a known bug brings: `{ file: [specifier, ...] }` becomes `file: import 'specifier' <ending>`,
 * one line per listed specifier (list a specifier twice when the file imports it twice). The ending is how the judgment words
 * it: `NOT_ALLOWED`, `FORBIDDEN` or a text of its own.
 */
export function importBugLines(known: Readonly<Record<string, readonly string[]>>, ending: string): string[] {
  return Object.entries(known).flatMap(([file, specifiers]) => specifiers.map((specifier) => `${file}: import '${specifier}' ${ending}`))
}

/** Paths that must exist and paths that must not, from `srcRoot`. */
export function pathViolations(srcRoot: string, expectation: { present?: readonly string[]; absent?: readonly string[] }): string[] {
  const out: string[] = []
  for (const path of expectation.present ?? []) if (!sourceExists(srcRoot, path)) out.push(`missing: ${path}`)
  for (const path of expectation.absent ?? []) if (sourceExists(srcRoot, path)) out.push(`must not exist: ${path}`)
  return out
}

/** Every path in `paths` must be one of `allowed` (exact names or patterns); `required` paths must be in the list. */
export function allowedPathViolations(paths: readonly string[], allowed: RegExp, required: readonly string[] = []): string[] {
  const out = paths.filter((path) => !plain(allowed).test(path)).map((path) => `not allowed here: ${path}`)
  for (const path of required) if (!paths.includes(path)) out.push(`missing: ${path}`)
  return out
}

// ---------------------------------------------------------------- imports and text

export interface ImportRule {
  /** Every specifier must match one of these. Left out: any specifier passes this part. */
  allowed?: readonly RegExp[]
  /** No specifier may match this. */
  forbidden?: RegExp
  /** The text must not match this. */
  body?: RegExp
  /** A specifier that matches `pattern` may appear only in the listed files (paths as read). */
  confined?: readonly { pattern: RegExp; only: readonly string[] }[]
  /** How specifiers are read from the text. Default: the imports that start a line. */
  read?: (text: string) => string[]
  /** A named exception: this file may use this specifier. */
  except?: (path: string, specifier: string) => boolean
  /** Rewrites the text of a file before it is read (a named exception that removes one line). */
  prepare?: (path: string, text: string) => string
}

/** A copy of the pattern that remembers nothing between calls. */
export const plain = (pattern: RegExp): RegExp => new RegExp(pattern.source, pattern.flags.replace(/[gy]/g, ''))

export function importViolations(files: readonly SourceFile[], rule: ImportRule): string[] {
  const out: string[] = []
  for (const file of files) {
    const text = rule.prepare ? rule.prepare(file.path, file.text) : file.text
    for (const specifier of (rule.read ?? importSpecifiers)(text)) {
      if (rule.except?.(file.path, specifier)) continue
      if (rule.allowed && !rule.allowed.some((pattern) => plain(pattern).test(specifier))) {
        out.push(`${file.path}: import '${specifier}' is not on the allowed list`)
      }
      if (rule.forbidden && plain(rule.forbidden).test(specifier)) out.push(`${file.path}: import '${specifier}' is forbidden here`)
      for (const { pattern, only } of rule.confined ?? []) {
        if (plain(pattern).test(specifier) && !only.includes(file.path)) out.push(`${file.path}: import '${specifier}' is allowed only in ${only.join(', ')}`)
      }
    }
    const found = rule.body ? plain(rule.body).exec(text) : null
    if (found) out.push(`${file.path}: uses '${found[0]}'`)
  }
  return out
}

/** The specifiers of one file must be exactly `expected` (order does not matter). */
export function exactImportViolations(file: SourceFile, expected: readonly string[], read: (text: string) => string[] = importSpecifiers): string[] {
  return listDifference(read(file.text), expected).map((line) => `${file.path}: import ${line}`)
}

/** What a file must and must not import. */
export function importPresenceViolations(file: SourceFile, expectation: { has?: readonly string[]; lacks?: readonly string[] }): string[] {
  const specifiers = importSpecifiers(file.text)
  const out: string[] = []
  for (const specifier of expectation.has ?? []) if (!specifiers.includes(specifier)) out.push(`${file.path}: does not import '${specifier}'`)
  for (const specifier of expectation.lacks ?? []) if (specifiers.includes(specifier)) out.push(`${file.path}: imports '${specifier}'`)
  return out
}

/** Text that no file may carry, each with its own reason. */
export function textViolations(files: readonly SourceFile[], banned: readonly { pattern: RegExp; reason: string }[]): string[] {
  const out: string[] = []
  for (const file of files) {
    for (const { pattern, reason } of banned) {
      const found = plain(pattern).exec(file.text)
      if (found) out.push(`${file.path}: ${reason} ('${found[0]}')`)
    }
  }
  return out
}

/** Files with `max` lines or more (lines counted as the text split on newlines). */
export function lineCountViolations(files: readonly SourceFile[], below: number): string[] {
  return files
    .map((file) => ({ path: file.path, lines: file.text.split('\n').length }))
    .filter((file) => file.lines >= below)
    .map((file) => `${file.path}: ${file.lines} lines, it must stay under ${below}`)
}

/** Every `<style>` tag of the given files must carry `scoped`. */
export function unscopedStyleViolations(files: readonly SourceFile[]): string[] {
  const out: string[] = []
  for (const file of files) {
    for (const tag of file.text.match(/<style[^>]*>/g) ?? []) if (!tag.includes('scoped')) out.push(`${file.path}: ${tag}`)
  }
  return out
}

// ---------------------------------------------------------------- who uses a part

/**
 * The files under `folder` whose text mentions `mention` must be exactly `users` (paths from `srcRoot`), and for the users
 * named in `imports` the specifiers that mention it must be exactly the listed ones.
 */
export function consumerViolations(
  srcRoot: string,
  expectation: { folder: string; mention: RegExp; users: readonly string[]; imports?: Readonly<Record<string, readonly string[]>> },
): string[] {
  const found = filesUnder(srcRoot, expectation.folder)
    .map((path) => `${expectation.folder}/${path}`)
    .filter((path) => plain(expectation.mention).test(readSource(srcRoot, path)))
  const out = listDifference(found, expectation.users).map((line) => `users ${line}`)
  for (const [user, wanted] of Object.entries(expectation.imports ?? {})) {
    const actual = importSpecifiers(readSource(srcRoot, user)).filter((specifier) => plain(expectation.mention).test(specifier))
    out.push(...listDifference(actual, wanted).map((line) => `${user}: import ${line}`))
  }
  return out
}
