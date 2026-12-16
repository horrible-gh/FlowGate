// Readers for the module specifiers of a source file. They look at the raw text, the way the boundary checks always did,
// so a specifier written in a comment line that starts with `import` is read too.

const STATIC_IMPORT = /^\s*import\s[^'"]*['"]([^'"]+)['"]/gm
const TYPED_IMPORT = /^\s*import\s([^'"]*?)\s*(?:from\s*)?['"]([^'"]+)['"]/gm
const DYNAMIC_IMPORT = /\bimport\(\s*['"]([^'"]+)['"]\s*\)/g
const REEXPORT = /^\s*export\s[^'"]*?\sfrom\s*['"]([^'"]+)['"]/gm
const IMPORT_OR_EXPORT = /(?:import|export)\s+(?:[^'";]*?\s+from\s*)?['"]([^'"]+)['"]/g

/** Specifiers of the import statements that start a line (type imports and side-effect imports included). */
export function importSpecifiers(text: string): string[] {
  return [...text.matchAll(STATIC_IMPORT)].map((match) => match[1]!)
}

/** The import statements that start a line, from the word `import` to the closing quote. */
export function importStatements(text: string): string[] {
  return [...text.matchAll(STATIC_IMPORT)].map((match) => match[0].trimStart())
}

export interface ImportRef {
  spec: string
  /** A statement written as `import type ...`. */
  typeOnly: boolean
}

/** Line-start imports with their type-only flag, then the dynamic `import('...')` calls. */
export function importRefs(text: string): ImportRef[] {
  const statics = [...text.matchAll(TYPED_IMPORT)].map((match) => ({ spec: match[2]!, typeOnly: /^type\s/.test(match[1]!.trim()) }))
  const dynamics = [...text.matchAll(DYNAMIC_IMPORT)].map((match) => ({ spec: match[1]!, typeOnly: false }))
  return [...statics, ...dynamics]
}

/** Everything a file depends on: its imports, its dynamic imports and its `export ... from` re-exports. */
export function moduleSpecifiers(text: string): string[] {
  const reexports = [...text.matchAll(REEXPORT)].map((match) => match[1]!)
  return [...importRefs(text).map((ref) => ref.spec), ...reexports]
}

/** Every `import ... from '...'` and `export ... from '...'` anywhere in the text, not only at a line start. */
export function anyModuleSpecifiers(text: string): string[] {
  return [...text.matchAll(IMPORT_OR_EXPORT)].map((match) => match[1]!)
}
