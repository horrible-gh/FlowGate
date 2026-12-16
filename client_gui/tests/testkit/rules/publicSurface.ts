import { posix } from 'node:path'
import { filesUnder, listDifference, readSource, sourceExists } from '@testkit/rules/folderRules'
import { scanCode } from '@testkit/rules/sourceFiles'

// The runtime names a source module exports, read from its text. Types are not counted, and `export * from` is followed
// the way a module loader follows it: a name that two star sources both bring in is left out.

const DECLARATIONS: RegExp[] = [
  /\bexport\s+(?:declare\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)/g,
  /\bexport\s+(?:declare\s+)?(?:const|let|var)\s+(?!enum\b)([A-Za-z_$][\w$]*)/g,
  /\bexport\s+(?:declare\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)/g,
  /\bexport\s+(?:declare\s+)?(?:const\s+)?enum\s+([A-Za-z_$][\w$]*)/g,
]
const NAMED_LIST = /\bexport\s*\{([^}]*)\}/g
const STAR_AS = /\bexport\s*\*\s*as\s+([A-Za-z_$][\w$]*)\s+from/g
const STAR_FROM = /\bexport\s*\*\s*from\s*['"]([^'"]+)['"]/g
const DEFAULT_EXPORT = /\bexport\s+default\b/

function resolveSpecifier(srcRoot: string, from: string, specifier: string): string {
  let base: string
  if (specifier.startsWith('@/')) base = specifier.slice(2)
  else if (specifier.startsWith('@shared/')) base = `shared/${specifier.slice('@shared/'.length)}`
  else if (specifier.startsWith('.')) base = posix.normalize(posix.join(posix.dirname(from), specifier))
  else throw new Error(`${from}: cannot follow '${specifier}' (not a source module)`)
  for (const candidate of [base, `${base}.ts`, `${base}.vue`, `${base}/index.ts`]) {
    if (/\.(?:ts|vue)$/.test(candidate) && sourceExists(srcRoot, candidate)) return candidate
  }
  throw new Error(`${from}: no source file for '${specifier}'`)
}

function exportsOf(srcRoot: string, modulePath: string, trail: readonly string[]): Set<string> {
  if (trail.includes(modulePath)) return new Set()
  if (modulePath.endsWith('.vue')) return new Set(['default'])
  const code = scanCode(readSource(srcRoot, modulePath)).code
  const local = new Set<string>()
  for (const pattern of DECLARATIONS) for (const match of code.matchAll(new RegExp(pattern.source, 'g'))) local.add(match[1]!)
  if (DEFAULT_EXPORT.test(code)) local.add('default')
  for (const match of code.matchAll(STAR_AS)) local.add(match[1]!)
  for (const match of code.matchAll(NAMED_LIST)) {
    for (const item of match[1]!.split(',').map((text) => text.trim()).filter(Boolean)) {
      if (/^type\s/.test(item)) continue
      local.add(item.split(/\s+as\s+/).pop()!.trim())
    }
  }
  const brought = new Map<string, number>()
  for (const match of code.matchAll(STAR_FROM)) {
    const names = exportsOf(srcRoot, resolveSpecifier(srcRoot, modulePath, match[1]!), [...trail, modulePath])
    for (const name of names) if (name !== 'default') brought.set(name, (brought.get(name) ?? 0) + 1)
  }
  for (const [name, count] of brought) if (count === 1) local.add(name)
  return local
}

/** The runtime export names of a module (path from `srcRoot`), sorted. `export { default as X } from './X.vue'` counts as `X`. */
export function runtimeExports(srcRoot: string, modulePath: string): string[] {
  return [...exportsOf(srcRoot, modulePath, [])].sort()
}

/** The names of the `.ts` files directly in `features/document/api`, without the ending, sorted. */
export function documentApiAreas(srcRoot: string): string[] {
  return filesUnder(srcRoot, 'features/document/api').filter((path) => !path.includes('/') && path.endsWith('.ts')).map((path) => path.slice(0, -3)).sort()
}

/**
 * The document feature re-exports every api file, the common error file and the edit session model, and nothing else.
 * `required` names must be among the exports.
 */
export function documentSurfaceViolations(srcRoot: string, required: readonly string[] = []): string[] {
  const actual = runtimeExports(srcRoot, 'features/document/index.ts')
  const modules = [...documentApiAreas(srcRoot).map((area) => `features/document/api/${area}.ts`), 'features/document/documentError.ts', 'features/document/cardEditSession.ts']
  const expected = modules.flatMap((path) => runtimeExports(srcRoot, path)).sort()
  const out = listDifference(actual, expected)
  for (const name of required) if (!actual.includes(name)) out.push(`missing: ${name}`)
  return out
}

/**
 * Every export of `features/document/api/<area>.ts` starts with its area (an optional `to` first, any case), except the
 * `established` names, which must all be there.
 */
export function areaPrefixViolations(srcRoot: string, area: string, established: readonly string[] = []): string[] {
  const names = runtimeExports(srcRoot, `features/document/api/${area}.ts`)
  const out = established.filter((name) => !names.includes(name)).map((name) => `${area}.ts: missing established name ${name}`)
  const prefix = new RegExp(`^(to)?${area}`, 'i')
  for (const name of names) if (!established.includes(name) && !prefix.test(name)) out.push(`${area}.ts: ${name} does not start with ${area}`)
  return out
}

/** The names the common error file exports must all start with `document`. */
export function documentErrorNameViolations(srcRoot: string): string[] {
  return runtimeExports(srcRoot, 'features/document/documentError.ts').filter((name) => !/^document/.test(name)).map((name) => `documentError.ts: ${name}`)
}
