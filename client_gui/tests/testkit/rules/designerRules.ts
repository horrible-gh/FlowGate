import type { SourceFile } from '@testkit/rules/folderRules'
import { filesUnder, importViolations, listDifference, plain, readClientFile, readFolder, readSource } from '@testkit/rules/folderRules'
import { anyModuleSpecifiers, importSpecifiers, importStatements, moduleSpecifiers } from '@testkit/rules/importScan'

// Judgments over the designer part: the center, the context menu and the files the server graph source needs.
// Each function answers a list of lines, one per violation; an empty list means the rule holds.

// ---------------------------------------------------------------- center

/** The center files that hold the model, the rules and the session: no screen and no vue flow may reach them. */
export const PURE_CENTER_PATH = /^(graph\/|flowTabs\.ts$|canvasView\.ts$|designerCenterSession\.ts$|layoutSaveQueue\.ts$)/

/**
 * Every center file may import only vue, vue-i18n, the project surface, the card ids, the node kinds, the shared ui and flow
 * marks and its own files; only the canvas folder may import vue flow, and only the canvas screen the base style.
 * A relative import leaves a file's folder only from a subfolder (and for the shared ui parts).
 */
export function centerImportViolations(files: readonly SourceFile[]): string[] {
  const out: string[] = []
  for (const file of files) {
    const depth = file.path.split('/').length - 1
    const ui = new RegExp(`^${'\\.\\./'.repeat(3 + depth)}components/(ui|flow)/[A-Za-z]+\\.vue$`)
    const allowed = [
      /^vue$/, /^vue-i18n$/, /^@\/features\/project$/, /^@\/features\/project\/cardIds$/, /^@\/features\/palette\/flowNodeKinds$/, ui,
      /^\.\/[A-Za-z/]+(\.vue)?$/, /^\.\.\/[A-Za-z/]+(\.vue)?$/,
    ]
    if (file.path.startsWith('canvas/')) allowed.push(/^@vue-flow\/core$/)
    // the canvas screen also reads whether its tab is the shown one
    if (file.path === 'canvas/FlowCanvas.vue') allowed.push(/^@vue-flow\/core\/dist\/style\.css$/, /^@\/core\/overlay\/panes$/)
    out.push(...importViolations([file], { allowed }))
    for (const specifier of importSpecifiers(file.text)) {
      if (specifier.startsWith('../') && !ui.test(specifier) && depth === 0) out.push(`${file.path}: import '${specifier}' leaves the center folder`)
    }
  }
  return out
}

/** The center files that do not load the shared base style of vue flow, among those that load it: exactly `owners`. */
export function baseStyleViolations(files: readonly SourceFile[], owners: readonly string[]): string[] {
  const loading = files.filter((file) => importSpecifiers(file.text).includes('@vue-flow/core/dist/style.css')).map((file) => file.path)
  return listDifference(loading, owners)
}

/** The vue flow package is pinned to one version in the package file and the lock file, and no other vue flow package is added. */
export function vueFlowPinViolations(srcRoot: string, version: string): string[] {
  const out: string[] = []
  const pkg = JSON.parse(readClientFile(srcRoot, 'package.json')) as Record<string, Record<string, string> | undefined>
  if (pkg.dependencies?.['@vue-flow/core'] !== version) out.push(`package.json: @vue-flow/core is ${pkg.dependencies?.['@vue-flow/core']}, expected ${version}`)
  const names = Object.keys({ ...pkg.dependencies, ...pkg.devDependencies }).filter((name) => name.startsWith('@vue-flow/'))
  out.push(...listDifference(names, ['@vue-flow/core']).map((line) => `package.json: vue flow packages ${line}`))
  const lock = JSON.parse(readClientFile(srcRoot, 'package-lock.json')) as {
    packages: Record<string, { version?: string; dependencies?: Record<string, string> }>
  }
  if (lock.packages['']?.dependencies?.['@vue-flow/core'] !== version) out.push(`package-lock.json: root entry is not ${version}`)
  if (lock.packages['node_modules/@vue-flow/core']?.version !== version) out.push(`package-lock.json: installed version is not ${version}`)
  return out
}

/** Every line of every import statement of the given files, from the word `import` to the closing quote. */
export const statementLines = (files: readonly SourceFile[]): { path: string; line: string }[] =>
  files.flatMap((file) => importStatements(file.text).map((line) => ({ path: file.path, line })))

/** Files of the list that run longer than `limit` lines (lines counted as the text split on newlines). */
export function longerThan(files: readonly SourceFile[], limit: number): string[] {
  return files.filter((file) => file.text.split('\n').length > limit).map((file) => `${file.path}: ${file.text.split('\n').length} lines, the limit is ${limit}`)
}

/** Import statements that must be type-only, and that must not name a transport. */
export function typeOnlyImportViolations(file: SourceFile): string[] {
  return statementLines([file])
    .filter(({ line }) => !/^import type /.test(line) || /@shared\/|axios|pinia/.test(line))
    .map(({ path, line }) => `${path}: ${line}`)
}

/** Import statements of pure logic: each from a sibling file with a plain relative path, and none of vue, vue flow, transport or screens. */
export function pureLogicImportViolations(file: SourceFile): string[] {
  return statementLines([file])
    .filter(({ line }) => !/from '\.\.?\/[A-Za-z/]+'$/.test(line) || /'vue'|@vue-flow|@shared|axios|pinia|\.vue'/.test(line))
    .map(({ path, line }) => `${path}: ${line}`)
}

/** Every import statement of the file must match the pattern. */
export function statementViolations(file: SourceFile, allowed: RegExp): string[] {
  return statementLines([file]).filter(({ line }) => !plain(allowed).test(line)).map(({ path, line }) => `${path}: ${line}`)
}

// ---------------------------------------------------------------- list constants

/**
 * The words of an exported list constant, read from the text: the quoted words inside its brackets, with each spread of another
 * constant of the same text replaced by that constant's words. A constant that is not found gives an empty list.
 */
export function commandList(text: string, name: string, seen: readonly string[] = []): string[] {
  if (seen.includes(name)) return []
  const body = new RegExp(`const ${name}\\b[^=]*=\\s*(?:Object\\.freeze\\()?\\[([\\s\\S]*?)\\]\\s*\\)?\\s*(?:\\n|$)`).exec(text)?.[1] ?? ''
  const words: string[] = []
  for (const part of body.matchAll(/'([^']+)'|\.\.\.([A-Z_]+)/g)) {
    if (part[1] !== undefined) words.push(part[1])
    else words.push(...commandList(text, part[2]!, [...seen, name]))
  }
  return words
}

// ---------------------------------------------------------------- context menu

export const CONTEXT_MENU_KEY = "Symbol.for('flowgate.designer.contextMenu')"

/** The folder's own files may import only vue, vue-i18n, their siblings and two overlay helpers, and call no transport. */
export function menuPartViolations(files: readonly SourceFile[]): string[] {
  return importViolations(files, {
    read: anyModuleSpecifiers,
    allowed: [/^(?:vue|vue-i18n|\.\/[A-Za-z]+(?:\.vue)?|\.\.\/\.\.\/\.\.\/core\/overlay\/(?:zIndex|focusReturn|panes))$/],
    body: /\b(?:fetch|XMLHttpRequest|WebSocket|defineStore|localStorage|sessionStorage)\b|\bimport\s*\(/,
  })
}

/**
 * Only the designer shell imports the menu view and its connector (and mounts the view once); no other file under `src` outside
 * the menu folder imports or mounts it or calls the right button guard. The files that carry the injection key must be `injecting`.
 * `reader` is the one other file that may import menu modules, exactly its listed ones (dynamic imports count); it mounts no view.
 */
export function menuInstallViolations(
  srcRoot: string, menuFolder: string, shellPath: string, expectedShellImports: readonly string[], injecting: readonly string[],
  reader?: { readonly path: string; readonly imports: readonly string[] },
): string[] {
  const out: string[] = []
  const found: string[] = []
  for (const path of filesUnder(srcRoot, '').filter((name) => /\.(vue|ts|tsx)$/.test(name))) {
    if (path.startsWith(`${menuFolder}/`)) continue
    const text = readSource(srcRoot, path)
    const specifiers = [...new Set([...anyModuleSpecifiers(text), ...moduleSpecifiers(text)])]
      .filter((specifier) => /(?:^|\/)contextMenu(?:\/|$)/.test(specifier))
    if (path === shellPath) {
      out.push(...listDifference(specifiers, expectedShellImports).map((line) => `${path}: import ${line}`))
      if ((text.match(/<DesignerContextMenu\b/g) ?? []).length !== 1) out.push(`${path}: the menu view must be mounted exactly once`)
    } else {
      if (path === reader?.path) out.push(...listDifference(specifiers, reader.imports).map((line) => `${path}: import ${line}`))
      else for (const specifier of specifiers) out.push(`${path}: imports '${specifier}'`)
      if (/<DesignerContextMenu\b/.test(text)) out.push(`${path}: mounts the menu view`)
    }
    if (/\battachRightButtonGuard\s*\(/.test(text)) out.push(`${path}: calls the right button guard`)
    if (text.includes(CONTEXT_MENU_KEY)) found.push(path)
  }
  return [...out, ...listDifference(found, injecting).map((line) => `injecting files ${line}`)]
}

/** The connector folder: its own files, and the modules each may import, with no transport and no revert path. */
export function menuConnectorViolations(files: readonly SourceFile[], expectedNames: readonly string[]): string[] {
  // Each banned text is read by its own call: a call reports only the first match in a file, so one text cannot hide the other.
  const bodyOnly = (body: RegExp): string[] => importViolations(files, { read: () => [], body })
  return [
    ...listDifference(files.map((file) => file.path), expectedNames).map((line) => `connector files ${line}`),
    ...importViolations(files, {
      read: anyModuleSpecifiers,
      allowed: [/^(?:vue|vue-i18n|\.\.\/[A-Za-z]+|\.\/(?:DesignerMenuActions\.vue|menuActions|actionMessages)|\.\.\/\.\.\/\.\.\/\.\.\/components\/ui\/[A-Za-z]+\.vue|\.\.\/\.\.\/center\/(?:designerCenterSession|graph\/flowGraph|graph\/edgeProgress|run\/flowRunLock|run\/flowCardMenu)|@\/features\/palette\/paletteCatalog)$/],
    }),
    ...bodyOnly(/@\/features\/project/),
    ...bodyOnly(/\b(?:fetch|XMLHttpRequest|WebSocket|defineStore|localStorage|sessionStorage|postRequest|getRequest|axios)\b|\bimport\s*\(|\/api\/v1|dispose\(|base-revert|revertAll|untracked|git\/branches/),
  ]
}

/** The requests the project api file adds for the file and group commands: their kind and route text, in order. */
export function addedRoutes(apiText: string, marker: string): string[] {
  const added = apiText.slice(apiText.indexOf(marker))
  return [...added.matchAll(/(patchRequest|putRequest|postRequest|postFormRequest|downloadBlobRequest|api\.delete)(?:<[^(]*>)?\(\s*`([^`]+)`/g)].map((match) => `${match[1]} ${match[2]}`)
}

/** The unimplemented commands must not appear as a quoted word in the given texts. */
export function commandMentionViolations(files: readonly SourceFile[], commands: readonly string[]): string[] {
  const out: string[] = []
  for (const file of files) for (const command of commands) if (file.text.includes(`'${command}'`)) out.push(`${file.path}: mentions '${command}'`)
  return out
}

/** The `--fg2-` variables a file uses (`var(--fg2-x)`) must all be defined by the theme file; at least one must be used. */
export function themeTokenViolations(viewText: string, themeText: string): string[] {
  const defined = new Set([...themeText.matchAll(/(--fg2-[\w-]+)\s*:/g)].map((match) => match[1]!))
  const used = [...viewText.matchAll(/var\((--fg2-[\w-]+)/g)].map((match) => match[1]!)
  if (used.length === 0) return ['no theme variable is used']
  return used.filter((token) => !defined.has(token)).map((token) => `${token} is not defined by the theme`)
}

/** All the files under `folder` read as source files (every extension), for the places that need exact names. */
export const everyFileOf = (srcRoot: string, folder: string): SourceFile[] => readFolder(srcRoot, folder, { recursive: false, extensions: /\.(ts|vue)$/ })

// ---------------------------------------------------------------- top band

/** What each top band file may write to `localStorage`: only the header writes, and only the preferred language. */
export function storageWriteViolations(files: readonly SourceFile[], writer: string, expected: readonly string[]): string[] {
  const out: string[] = []
  for (const file of files) {
    const writes = [...file.text.matchAll(/localStorage\.(\w+)\(([^)]*)\)/g)].map((match) => `${match[1]}(${match[2]})`)
    out.push(...listDifference(writes, file.path === writer ? expected : []).map((line) => `${file.path}: storage write ${line}`))
  }
  return out
}

/** The top band binds no keyboard shortcut of its own. */
export function shortcutViolations(files: readonly SourceFile[]): string[] {
  const banned = [
    /ctrlKey|metaKey|altKey|shiftKey|window\.addEventListener\('keydown'|document\.addEventListener\('keydown'/,
    /Ctrl|F5|Shift\+/,
  ]
  return files.flatMap((file) => banned.filter((pattern) => plain(pattern).test(file.text)).map((pattern) => `${file.path}: ${String(pattern)}`))
}

export interface TopMenuModel {
  DESIGNER_MENUS: readonly { key: string; entries: readonly { kind: string; command?: string }[] }[]
}

/** The menu bar has the six menus, no save and no AI command, and the toolbar offers no add node or connect tool. */
export function topMenuViolations(model: TopMenuModel, toolbarText: string): string[] {
  const out = listDifference(model.DESIGNER_MENUS.map((menu) => menu.key), ['file', 'edit', 'run', 'view', 'window', 'help']).map((line) => `menus ${line}`)
  const commands = model.DESIGNER_MENUS.flatMap((menu) => menu.entries).flatMap((entry) => (entry.kind === 'command' ? [entry.command ?? ''] : []))
  out.push(...commands.filter((command) => /save|^ai\./.test(command)).map((command) => `menu command ${command}`))
  const toolKeys = [...toolbarText.matchAll(/gui\.designer\.top\.tools\.(\w+)/g)].map((match) => match[1]!)
  out.push(...toolKeys.filter((key) => /node|connect/.test(key)).map((key) => `toolbar tool ${key}`))
  out.push(...listDifference([...new Set(toolKeys.filter((key) => /select/.test(key)))], ['select_mode', 'select_mode_off', 'select_mode_on']).map((line) => `select tools ${line}`))
  if (/data-command="(?!edit\.|view\.|run\.validate")/.test(toolbarText)) out.push('toolbar has a command outside edit, view and validate')
  return out
}

/** The header keeps its side groups at content width and hides the labels visually (not by `display: none`) on narrow windows. */
export function headerWidthViolations(headerText: string): string[] {
  const out: string[] = []
  const columns = 'grid-template-columns: minmax(max-content, 1fr) minmax(220px, 680px) minmax(max-content, 1fr);'
  if (!headerText.includes(columns)) out.push('the header grid no longer keeps the side groups at content width')
  const compact = headerText.slice(headerText.indexOf('@media (max-width: 1199px)'))
  if (!/\.designer-header-label \{[^}]*clip: rect\(0 0 0 0\)/.test(compact)) out.push('the narrow rule does not clip the labels')
  if (/display: none/.test(compact)) out.push('the narrow rule hides something with display: none')
  const labels = (headerText.match(/class="designer-header-label"/g) ?? []).length
  if (labels !== 2) out.push(`the header has ${labels} labels, expected 2`)
  return out
}
