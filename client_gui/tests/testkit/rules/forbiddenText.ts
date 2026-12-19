import { existsSync, readdirSync } from 'node:fs'
import { basename, join, relative, resolve } from 'node:path'
import { filesUnder, readSource } from '@testkit/rules/folderRules'
import { readText } from '@testkit/rules/sourceFiles'

// Words and calls that must appear nowhere in a source tree, read from the files.

// ---------------------------------------------------------------- browser-native dialogs

const NAMES = 'confirm|alert|prompt'
const ON_WINDOW = new RegExp(`\\b(?:window|globalThis|self)\\s*\\??\\.\\s*(?:${NAMES})\\b`, 'g')
const BARE_CALL = new RegExp(`(?<![\\w$.])(${NAMES})\\s*\\(`, 'g')
const METHOD_DECLARATION = new RegExp(`^\\s*(?:async\\s+)?(?:${NAMES})\\s*\\(.*\\)\\s*[:{]`)
const IN_COMMENT = /(^|[^:])\/\/|\/\*|<!--|^\s*\*/

// A bare `confirm(` is fine when the file declares or destructures its own `confirm`.
function declaresLocal(src: string, name: string): boolean {
  return new RegExp(`\\bfunction\\s+${name}\\b|\\b(?:const|let|var)\\s+${name}\\b|[{,]\\s*${name}\\s*[,}]`).test(src)
}

/** The lines of a source text that call a browser-native confirm, alert or prompt, as `<line number>  <text>`. */
export function nativeDialogUses(src: string): string[] {
  const hits: string[] = []
  src.split('\n').forEach((line, i) => {
    const found = [...line.matchAll(ON_WINDOW)].map((match) => match.index).concat(
      [...line.matchAll(BARE_CALL)]
        .filter((match) => !declaresLocal(src, match[1]!) && !METHOD_DECLARATION.test(line))
        .map((match) => match.index),
    )
    if (found.some((at) => !IN_COMMENT.test(line.slice(0, at)))) hits.push(`${i + 1}  ${line.trim()}`)
  })
  return hits
}

/** The `.ts` and `.vue` files of the source tree, as paths from its root. */
export const codeFilesOf = (srcRoot: string): string[] => filesUnder(srcRoot, '').filter((path) => /\.(ts|vue)$/.test(path))

/** Every use of a native dialog in the source tree, as `<file>:<line>  <text>`. */
export function nativeDialogViolations(srcRoot: string): string[] {
  return codeFilesOf(srcRoot).flatMap((path) => nativeDialogUses(readSource(srcRoot, path)).map((hit) => `${path}:${hit}`))
}

// ---------------------------------------------------------------- a removed setting

// The names are put together here so this file does not spell them either.
const REMOVED_NAMES = [['after', 'review'].join('_'), ['after', 'Review'].join(''), ['검수', '뒤', '진행'].join(' ')]
const TEXT_FILES = /\.(ts|vue|js|json|md|css|html)$/

function textFilesUnder(dir: string): string[] {
  if (!existsSync(dir)) return []
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = join(dir, entry.name)
    if (entry.isDirectory()) return entry.name === 'node_modules' ? [] : textFilesUnder(full)
    return TEXT_FILES.test(entry.name) ? [full] : []
  })
}

/** The client folders that must not name the removed setting: src, preview and tests, given by their absolute paths. */
export function clientFolders(srcRoot: string, testsRoot: string): string[] {
  return [srcRoot, resolve(srcRoot, '..', 'preview'), testsRoot]
}

/** Removed setting names used in the given text. */
export function removedNamesInText(text: string): string[] {
  // The server's current exhaustion-only field is distinct from the removed setting.
  // Only that exact name and its own per-kind defaults (`_run` / `_test`) are excluded; other suffixes remain banned.
  const currentExhaustionField = new RegExp(`${REMOVED_NAMES[0]}_exhausted(?:_run|_test)?(?![\\w])`, 'g')
  const remaining = text.replace(currentExhaustionField, ' ')
  return REMOVED_NAMES.filter((name) => remaining.includes(name))
}

/** Files under the folders that spell one of the removed names, as `<file>: <name>`. Paths are shown from the folder above the first one. */
export function removedNameViolations(folders: readonly string[]): string[] {
  const base = resolve(folders[0]!, '..')
  return folders.flatMap(textFilesUnder).flatMap((file) => {
    const text = readText(file)
    return removedNamesInText(text).map((name) => `${relative(base, file).replace(/\\/g, '/')}: ${name}`)
  })
}

// ---------------------------------------------------------------- the product name

/** The product name written as a literal in a file's code (comments left out). Files are given from the folder above src. */
export function productNameLiteralViolations(srcRoot: string, files: readonly string[]): string[] {
  const out: string[] = []
  for (const file of files) {
    const code = readText(resolve(srcRoot, '..', file))
      .replace(/\/\*[\s\S]*?\*\//g, '').replace(/<!--[\s\S]*?-->/g, '').replace(/\/\/.*$/gm, '')
    if (/\bFlowGate\b/.test(code)) out.push(file)
  }
  return out
}

/** The `.ts` files of one locale folder of the app dictionaries, as paths from the folder above src. */
export function appDictionaryParts(srcRoot: string, locale: string): string[] {
  const dir = `src/app/i18n/${locale}`
  return readdirSync(resolve(srcRoot, '..', dir)).filter((name) => name.endsWith('.ts')).map((name) => `${dir}/${name}`)
}

// ---------------------------------------------------------------- the kind key of a slot line

/**
 * Every slot list of the Inspector that offers line actions hands `nameKey` on next to `name` (as many `nameKey: k(` as
 * `name: t(k(`), and no other window opener is used. `callers` are the file names that open the line action.
 */
export function slotLineKeyViolations(srcRoot: string, callers: readonly string[]): string[] {
  const folder = 'features/designer/inspector'
  const files = filesUnder(srcRoot, folder).filter((path) => path.endsWith('.vue')).map((path) => ({ path, text: readSource(srcRoot, `${folder}/${path}`) }))
  const calling = files.filter((file) => file.text.includes('openCardLineAction('))
  const found = calling.map((file) => basename(file.path)).sort()
  const out: string[] = []
  for (const name of callers) if (!found.includes(name)) out.push(`missing caller: ${name}`)
  for (const name of found) if (!callers.includes(name)) out.push(`unexpected caller: ${name}`)
  for (const file of calling) {
    const names = file.text.match(/\bname: t\(k\(/g)?.length ?? 0
    const keys = file.text.match(/\bnameKey: k\(/g)?.length ?? 0
    if (keys !== names) out.push(`${file.path}: ${names} line names but ${keys} kind keys`)
    if (/openSlotWriteWindow|openDocumentAiWindow/.test(file.text)) out.push(`${file.path}: opens a window without the kind key`)
  }
  return out
}
