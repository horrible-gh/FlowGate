import { readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

// File listing and text reading for the structure checks. Only specs under tests/architecture use it.

export interface TreeRoots {
  testsRoot: string
  srcRoot: string
}

const here = dirname(fileURLToPath(import.meta.url))

/** The real `client_gui/tests` and `client_gui/src`. */
export const realRoots: TreeRoots = {
  testsRoot: resolve(here, '../..'),
  srcRoot: resolve(here, '../../../src'),
}

export const toPosix = (path: string): string => path.split(sep).join('/')

export function isDirectory(path: string): boolean {
  try {
    return statSync(path).isDirectory()
  } catch {
    return false
  }
}

/** Every file under `dir`, as paths relative to `dir` with `/`, sorted. Hidden files and folders are left out. */
export function listFiles(dir: string, prefix = ''): string[] {
  const found: string[] = []
  let names: string[]
  try {
    names = readdirSync(dir).sort()
  } catch {
    return found
  }
  for (const name of names) {
    if (name.startsWith('.')) continue
    const path = resolve(dir, name)
    const relative = prefix ? `${prefix}/${name}` : name
    if (isDirectory(path)) found.push(...listFiles(path, relative))
    else found.push(relative)
  }
  return found
}

/** The folders that hold at least one file, as paths relative to `dir`. Empty and hidden folders are not counted. */
export function listFolders(dir: string): string[] {
  const folders = new Set<string>()
  for (const file of listFiles(dir)) {
    const parts = file.split('/').slice(0, -1)
    for (let end = 1; end <= parts.length; end += 1) folders.add(parts.slice(0, end).join('/'))
  }
  return [...folders].sort()
}

export function readText(path: string): string {
  return readFileSync(path, 'utf8')
}

export const lineCount = (text: string): number => (text === '' ? 0 : text.split('\n').length - (text.endsWith('\n') ? 1 : 0))

export const lineOf = (text: string, index: number): number => text.slice(0, index).split('\n').length

export interface ScannedImport {
  specifier: string
  index: number
}

export interface ScannedCode {
  /**
   * The text with comments, string contents, regular expression bodies and the text parts of templates replaced by
   * spaces (same length). Code inside a template substitution is kept.
   */
  code: string
  /** Module specifiers of import / export-from / dynamic import / require. */
  imports: ScannedImport[]
}

const blank = (text: string): string => text.replace(/[^\n]/g, ' ')
const SPECIFIER_AFTER = /(?:\bfrom|\bimport\s*\(?|\brequire\s*\()\s*$/
const REGEX_AFTER = /(?:[(,=:[!&|?{};+\-*%<>~^]|\breturn|\btypeof|\bcase|\bdelete|\bvoid|\bthrow|\bnew|\belse|\bdo|\bin|\bof)\s*$/

function skipQuoted(text: string, start: number): number {
  const quote = text[start]
  let i = start + 1
  while (i < text.length && text[i] !== quote && text[i] !== '\n') {
    if (text[i] === '\\') i += 1
    i += 1
  }
  return Math.min(i + 1, text.length)
}

interface ScanResult {
  code: string
  /** Where scanning stopped: the end of the text, or the `}` that closes a template substitution. */
  end: number
}

/**
 * Scan from `start`. With `untilBrace` the scan is the inside of a template `${ ... }` and stops at the closing `}`
 * (which is left for the caller). Strings, comments and the text parts of templates are blanked; the code inside a
 * template substitution is scanned like any other code, so a call written there is still seen.
 */
function scanFrom(text: string, start: number, untilBrace: boolean, imports: ScannedImport[]): ScanResult {
  const parts: string[] = []
  let tail = ''
  let depth = 0
  const emit = (chunk: string) => {
    parts.push(chunk)
    tail = (tail + chunk).slice(-48)
  }
  let i = start
  while (i < text.length) {
    const ch = text[i]!
    const next = text[i + 1]
    if (ch === '/' && next === '/') {
      const end = text.indexOf('\n', i)
      const stop = end === -1 ? text.length : end
      emit(blank(text.slice(i, stop)))
      i = stop
      continue
    }
    if (ch === '/' && next === '*') {
      const end = text.indexOf('*/', i + 2)
      const stop = end === -1 ? text.length : end + 2
      emit(blank(text.slice(i, stop)))
      i = stop
      continue
    }
    if (ch === '"' || ch === "'") {
      const stop = skipQuoted(text, i)
      const literal = text.slice(i + 1, stop - 1)
      if (SPECIFIER_AFTER.test(tail)) {
        imports.push({ specifier: literal, index: i })
        emit(text.slice(i, stop))
      } else {
        emit(ch + blank(literal) + ch)
      }
      i = stop
      continue
    }
    if (ch === '`') {
      emit('`')
      i += 1
      let literalFrom = i
      while (i < text.length && text[i] !== '`') {
        if (text[i] === '\\') {
          i += 2
          continue
        }
        if (text[i] === '$' && text[i + 1] === '{') {
          emit(blank(text.slice(literalFrom, i)) + '${')
          const inner = scanFrom(text, i + 2, true, imports)
          emit(inner.code)
          i = inner.end
          if (text[i] === '}') {
            emit('}')
            i += 1
          }
          literalFrom = i
          continue
        }
        i += 1
      }
      i = Math.min(i, text.length)
      emit(blank(text.slice(literalFrom, i)))
      if (i < text.length) {
        emit('`')
        i += 1
      }
      continue
    }
    if (ch === '/' && (tail.trim() === '' || REGEX_AFTER.test(tail))) {
      let j = i + 1
      let inClass = false
      let closed = false
      while (j < text.length && text[j] !== '\n') {
        const c = text[j]
        if (c === '\\') {
          j += 2
          continue
        }
        if (c === '[') inClass = true
        else if (c === ']') inClass = false
        else if (c === '/' && !inClass) {
          closed = true
          break
        }
        j += 1
      }
      if (closed) {
        let end = j + 1
        while (/[a-z]/i.test(text[end] ?? '')) end += 1
        emit('/' + blank(text.slice(i + 1, j)) + '/' + text.slice(j + 1, end))
        i = end
        continue
      }
    }
    if (ch === '{') {
      depth += 1
    } else if (ch === '}') {
      if (untilBrace && depth === 0) return { code: parts.join(''), end: i }
      depth -= 1
    }
    emit(ch)
    i += 1
  }
  return { code: parts.join(''), end: text.length }
}

/**
 * Read TypeScript text just well enough to look at code only: strings and comments are blanked, imports are listed.
 * The text parts of a template literal are blanked, but the code inside its `${ ... }` is kept.
 */
export function scanCode(text: string): ScannedCode {
  const imports: ScannedImport[] = []
  const { code } = scanFrom(text, 0, false, imports)
  return { code, imports }
}
