import type { SourceFile } from '@testkit/rules/folderRules'
import { plain } from '@testkit/rules/folderRules'

// The language dictionaries of the client (Korean, English, Japanese) and the checks that compare them with each other
// and with the source that uses their keys. The dictionaries are plain data, so they are loaded by import.

export const LOCALES = ['ko', 'en', 'ja'] as const
export type Locale = (typeof LOCALES)[number]
export type Tree = Record<string, any>
export type Catalogs = Record<Locale, Tree>

/** The app dictionaries, `client_gui/src/app/i18n/<locale>.ts`. */
export async function appCatalogs(): Promise<Catalogs> {
  const [ko, en, ja] = await Promise.all([import('@/app/i18n/ko.ts'), import('@/app/i18n/en.ts'), import('@/app/i18n/ja.ts')])
  return { ko: ko.default as Tree, en: en.default as Tree, ja: ja.default as Tree }
}

/** The shared dictionaries, `client_gui/src/shared/i18n/<locale>.ts`. */
export async function sharedCatalogs(): Promise<Catalogs> {
  const [ko, en, ja] = await Promise.all([import('@shared/i18n/ko'), import('@shared/i18n/en'), import('@shared/i18n/ja')])
  return { ko: ko.default as Tree, en: en.default as Tree, ja: ja.default as Tree }
}

/** The displayed product name constant. */
export async function productNameConstant(): Promise<string> {
  return (await import('@shared/productName')).PRODUCT_NAME
}

/** Model constants of the source that the dictionaries must cover (plain data modules). */
export const models = {
  nodeKinds: () => import('@/features/palette/flowNodeKinds'),
  paletteCatalog: () => import('@/features/palette/paletteCatalog'),
  paletteIcons: () => import('@/features/palette/paletteIcons'),
  inspectorTabs: () => import('@/features/designer/inspector/inspectorTabs'),
  designerTop: () => import('@/features/designer/top/designerTop'),
}

/** Every leaf of a dictionary tree: path -> text. */
export function leafMap(value: unknown, prefix = '', out = new Map<string, string>()): Map<string, string> {
  if (value && typeof value === 'object') {
    for (const [key, child] of Object.entries(value)) leafMap(child, prefix ? `${prefix}.${key}` : key, out)
  } else {
    out.set(prefix, String(value))
  }
  return out
}

/** The paths of the leaves of a tree. */
export const leafKeys = (value: unknown): string[] => [...leafMap(value).keys()]

/** Every key path of a tree, branches included. */
export function keyPaths(value: unknown, prefix = ''): string[] {
  return value && typeof value === 'object'
    ? Object.entries(value as Record<string, unknown>).flatMap(([key, child]) => [`${prefix}${key}`, ...keyPaths(child, `${prefix}${key}.`)])
    : []
}

/** The names of the `{name}` parameters of a text, sorted and joined. */
export const parameterNames = (text: string): string =>
  [...text.matchAll(/\{(\w+)\}/g)].map((match) => match[1]).sort().join(',')

/** Every language has the same leaf keys as Korean, for the subtree `pick` chooses. */
export function keyParityViolations(catalogs: Catalogs, pick: (tree: Tree) => unknown = (tree) => tree): string[] {
  const base = leafKeys(pick(catalogs.ko)).sort()
  const out: string[] = []
  for (const locale of LOCALES.filter((name) => name !== 'ko')) {
    const other = new Set(leafKeys(pick(catalogs[locale])))
    for (const key of base) if (!other.has(key)) out.push(`${locale} lacks ${key}`)
    const known = new Set(base)
    for (const key of other) if (!known.has(key)) out.push(`${locale} has ${key}, ko does not`)
  }
  return out
}

/** Every key has the same named parameters in every language. */
export function parameterParityViolations(catalogs: Catalogs, pick: (tree: Tree) => unknown = (tree) => tree): string[] {
  const base = leafMap(pick(catalogs.ko))
  const out: string[] = []
  for (const locale of LOCALES.filter((name) => name !== 'ko')) {
    const other = leafMap(pick(catalogs[locale]))
    for (const [key, text] of base) {
      if (parameterNames(other.get(key) ?? '') !== parameterNames(text)) out.push(`${locale} ${key}: parameters differ from ko`)
    }
  }
  return out
}

/** The keys must exist in every language. */
export function missingKeyViolations(catalogs: Catalogs, keys: readonly string[]): string[] {
  const out: string[] = []
  for (const key of keys) for (const locale of LOCALES) if (!leafMap(catalogs[locale]).has(key)) out.push(`${locale} lacks ${key}`)
  return out
}

/** Every key written as a quoted literal in the files (found by `pattern`, key in group 1) must be in `known`. */
export function literalKeyViolations(files: readonly SourceFile[], pattern: RegExp, known: ReadonlySet<string>): string[] {
  const out: string[] = []
  for (const file of files) {
    for (const match of file.text.matchAll(new RegExp(plain(pattern).source, 'g'))) {
      if (!known.has(match[1]!)) out.push(`${file.path}: ${match[1]}`)
    }
  }
  return out
}

/** The quoted words of the array literal that a `const NAME ... = [ ... ]` declaration holds; empty when not found. */
export function quotedList(text: string, name: string): string[] {
  const list = new RegExp(`const ${name}[^=]*=\\s*\\[([\\s\\S]*?)\\]`).exec(text)?.[1] ?? ''
  return [...list.matchAll(/'([a-z_]+)'/g)].map((match) => match[1]!)
}

const filled = (value: unknown): boolean => Boolean(value)

/** Every notice code the git session can raise (`code: 'x'` and the `NOTICE_CODES` list) has a Korean notice text. */
export function sessionNoticeViolations(sessionText: string, korean: Tree): string[] {
  const codes = new Set<string>()
  for (const match of sessionText.matchAll(/code: '([a-z_]+)'/g)) codes.add(match[1]!)
  for (const code of quotedList(sessionText, 'NOTICE_CODES')) codes.add(code)
  const notices = (korean.git?.notice ?? {}) as Record<string, string>
  return [...codes].filter((code) => !filled(notices[code])).map((code) => `git.notice has no text for ${code}`)
}

/**
 * Every code the worktree session raises (`code: ...` values, `WORKTREE_NOTICE_CODES`, `APPLY_NOTICE_CODES`) has a notice
 * text, and every code of `WORKTREE_REASON_CODES` (and `unknown`) has a reason text. The lists must be found and hold enough
 * codes that a change of their shape cannot empty the check.
 */
export function worktreeNoticeViolations(sessionText: string, reasonsText: string, korean: Tree): string[] {
  const out: string[] = []
  const codes = new Set<string>()
  for (const match of sessionText.matchAll(/code: ([^,}\n]+)/g)) for (const word of match[1]!.matchAll(/'([a-z_]+)'/g)) codes.add(word[1]!)
  for (const name of ['WORKTREE_NOTICE_CODES', 'APPLY_NOTICE_CODES']) {
    const list = quotedList(sessionText, name)
    if (list.length === 0) out.push(`${name} was not found in the session`)
    for (const code of list) codes.add(code)
  }
  if (codes.size <= 40) out.push(`only ${codes.size} worktree notice codes were found, expected more than 40`)
  const git = (korean.git ?? {}) as { worktree?: { notice?: Record<string, string> }; reason?: Record<string, string> }
  for (const code of codes) if (!filled(git.worktree?.notice?.[code])) out.push(`git.worktree.notice has no text for ${code}`)
  const reasonCodes = quotedList(reasonsText, 'WORKTREE_REASON_CODES')
  if (reasonCodes.length <= 30) out.push(`only ${reasonCodes.length} reason codes were found, expected more than 30`)
  for (const code of [...reasonCodes, 'unknown']) if (!filled(git.reason?.[code])) out.push(`git.reason has no text for ${code}`)
  return out
}
