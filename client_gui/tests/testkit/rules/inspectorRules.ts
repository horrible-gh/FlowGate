import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, isAbsolute, join, relative, resolve } from 'node:path'
import { importRefs, moduleSpecifiers } from '@testkit/rules/importScan'

// The boundary rules of the bottom Inspector (`features/designer/inspector`): what may sit in its root, what the Frame, the
// parts and each feature folder may import, how the document feature is reached, and that no browser tab is opened.
// Data driven: the tables apply to every folder found under `inspector/features/`, so a new feature folder is checked
// without editing a spec. Each check takes a root folder (an Inspector folder, or a fake shaped like one) and answers
// the violations as lines that start with a rule code.

/** B1: what may sit directly in inspector/. Entries that are not created yet may be missing. */
const ROOT_ENTRIES = [
  'DesignerInspector.vue', 'InspectorHeader.vue', 'inspectorTabs.ts', 'inspectorRegistry.ts', 'inspectorTarget.ts',
  'inspectorHost.ts', 'useInspectorResource.ts', 'openDocument.ts', 'parts', 'features',
]

/** B1: not source: the folder's ignore rule that keeps parts/ tracked. */
const ROOT_NON_SOURCE = ['.gitignore']

const FRAME_FILES = ['DesignerInspector.vue', 'InspectorHeader.vue', 'inspectorTabs.ts']

const UI = (depth: number) => new RegExp(`^${'\\.\\./'.repeat(depth)}components/ui/[A-Za-z]+\\.vue$`)
// The inspector parts shared outside the Designer (Q&A windows, AI settings) live in components/inspector/.
const SHARED_PARTS = (depth: number) => new RegExp(`^${'\\.\\./'.repeat(depth)}components/inspector/[A-Za-z]+\\.vue$`)
const OWN = /^\.\/[A-Za-z]+(\.vue)?$/
const API_STORE = /^@shared\/|^@\/features\/|^pinia$|^axios$|^vue-router$/
const BODY_IO = /fetch\(|\baxios\b|defineStore|useProjectStore|localStorage|sessionStorage/

// B16: a pure shared module reaches no input, output or ambient environment. It is a wider list than BODY_IO, matched on the whole
// text (a comment too, so a hit there is a false alarm that fails loudly): every network, storage, messaging and timing global, the
// browser and process environment, store hooks, and any dynamic `import(` or `require(`, so a call with no import still fails.
const SHARED_PURE_IO = new RegExp([
  String.raw`\b(?:fetch|XMLHttpRequest|WebSocket|WebTransport|EventSource|BroadcastChannel|MessageChannel|MessagePort|Worker|SharedWorker|ServiceWorker)\b`,
  String.raw`\b(?:sendBeacon|postMessage|navigator|window|document|globalThis|location|history|localStorage|sessionStorage|indexedDB|caches|cookieStore|crypto)\b`,
  String.raw`\b(?:console|process|axios|defineStore|useProjectStore|setTimeout|setInterval|requestAnimationFrame|queueMicrotask|eval|Function)\b`,
  String.raw`\bimport\s*(?:\(|\.meta)|\brequire\s*\(`,
].join('|'))

interface ImportRule {
  /** Allowed import specifiers. `typeOnly` ones must be `import type`. */
  allowed: readonly (RegExp | { re: RegExp; typeOnly: true })[]
  /** Forbidden import specifiers (reported even when also allowed). */
  forbidden?: RegExp
  /** Forbidden source text. */
  body?: RegExp
}

/** B2: the Frame: no feature, parts, API or store. */
const FRAME_RULE: ImportRule = {
  allowed: [/^vue$/, /^vue-i18n$/, UI(3), OWN, /^\.\.\/\.\.\/palette\/flowNodeKinds$/, /^\.\.\/center\/graph\/flowGraph$/],
  forbidden: /^\.\/(features|parts)\/|^@shared\/|^@\/features\/|^pinia$|^axios$|^vue-router$|designerCenterSession|\/shell\//,
  body: /fetch\(|localStorage|sessionStorage|defineStore/,
}

/** B7: parts: display only. */
const PARTS_RULE: ImportRule = {
  allowed: [/^vue$/, /^vue-i18n$/, UI(4), SHARED_PARTS(4), OWN],
  forbidden: /^@shared\/|^@\/features\/|^pinia$|^axios$|^vue-router$|^\.\.\/features\//,
  body: BODY_IO,
}

/** B8 (with B7 for *Model.ts): the files of a feature folder, by kind. */
const FEATURE_RULES: readonly { kind: string; file: RegExp; rule: ImportRule }[] = [
  // The merge window list owns only modeless lifetime and card identity, never transport.
  { kind: 'windows', file: /^mergeWindows\.ts$/, rule: {
    allowed: [/^vue$/, OWN, { re: /^\.\.\/\.\.\/inspectorTarget$/, typeOnly: true }],
    forbidden: API_STORE, body: BODY_IO,
  } },
  // The shared test-card session composes the existing settings feature.
  { kind: 'session', file: /^testCardSession\.ts$/, rule: {
    allowed: [/^vue$/, OWN, /^\.\.\/settings\/(cardSettingsModel|useCardSettings)$/,
      /^\.\.\/\.\.\/(inspectorTarget|openDocument|useInspectorResource)$/, /^@\/features\/document$/],
    forbidden: /^@shared\/|^pinia$|^axios$|^vue-router$/,
  } },
  { kind: 'register', file: /^register\.ts$/, rule: { allowed: [OWN, { re: /^\.\.\/\.\.\/inspectorRegistry$/, typeOnly: true }], forbidden: API_STORE, body: BODY_IO } },
  { kind: 'messages', file: /^messages\.ts$/, rule: { allowed: [], body: BODY_IO } },
  { kind: 'model', file: /^[a-z][A-Za-z]*Model\.ts$/, rule: {
    allowed: [/^\.\/[A-Za-z]+Model$/, { re: /^\.\.\/\.\.\/inspectorTarget$/, typeOnly: true }],
    forbidden: /^vue$|^@shared\/|^@\/features\/|^pinia$|^axios$|^vue-router$/,
    body: BODY_IO,
  } },
  { kind: 'composable', file: /^use[A-Z][A-Za-z]*\.ts$/, rule: {
    allowed: [/^vue$/, OWN, /^\.\.\/\.\.\/(inspectorTarget|inspectorHost|openDocument|useInspectorResource)$/, /^@\/core\/auth\/currentUser$/, /^@\/core\/overlay\/panes$/, /^@\/features\/document$/],
    forbidden: /^@shared\/|^pinia$|^axios$|^vue-router$/,
    body: /\baxios\b|defineStore|localStorage|sessionStorage/,
  } },
  { kind: 'component', file: /^[A-Z][A-Za-z]*\.vue$/, rule: {
    allowed: [/^vue$/, /^vue-i18n$/, /^\.\.\/testSpec\/useTestCard$/, UI(5), SHARED_PARTS(5), OWN, /^\.\.\/\.\.\/parts\/[A-Za-z]+(\.vue)?$/, /^\.\.\/\.\.\/(inspectorTarget|inspectorHost|openDocument)$/],
    forbidden: API_STORE,
    body: BODY_IO,
  } },
]

/** B9: feature files that only show or declare: no transport of their own. */
const B9_FILE = /^(register|messages)\.ts$|\.vue$/
const B9_TRANSPORT = /fetch\(|\baxios\b|@shared\/api\b/

/** B11: what features/document may import besides its own files: the shared transport. */
const DOCUMENT_SHARED = /^@shared\/(api|apiErrors|canvasClient|permissions\/capabilities)$/
/** B11: the one line kind of features/document/index.ts (comments and blank lines aside). */
const DOCUMENT_INDEX_LINE = /^export \* from '\.\/[A-Za-z/]+'$/

/** B15: the one Inspector file every document open goes through; it opens the in-tab document window. */
const OPEN_DOCUMENT_FILE = 'openDocument.ts'
const OPENS_DOCUMENT_WINDOW = /^\s*import\s[^'"]*from\s*'@\/features\/documentWindow'/m
const WINDOW_OPEN = /\b(?:window|globalThis|self)\s*\.\s*open\s*\(/

/**
 * B14: undecided features. An undecided item may be named and drawn, disabled, but never operated: no feature file calls a
 * function, or wires a template handler, named after one. Comments are not source here.
 */
const UNDECIDED_MARKER = /expand|delegat|ai_delivery|tsc/i
// Vue scope functions whose names contain the marker 'tsc' by chance.
const SCOPE_APIS = ['effectScope', 'getCurrentScope']
const UNDECIDED_CALL = /(?<!function\s)(?<!\.)\b([A-Za-z_$][\w$]*)\s*\(/g
const UNDECIDED_HANDLER = /@(?:click|submit|change|input|keydown|keyup|update:[\w-]+)(?:\.[\w.]+)*="\s*([A-Za-z_$][\w$.]*)\s*"/g
const COMMENTS = /\/\*[\s\S]*?\*\/|<!--[\s\S]*?-->|(^|[^:'"`])\/\/[^\n]*/g

// These exact composition edges reuse the account role control and the settings panel. Invocation types use the project
// public type surface. No transport, arbitrary external feature, Frame edge or sibling implementation is allowed.
const ROLE_COMPOSITION_IMPORTS: Record<string, readonly { spec: string; typeOnly?: boolean }[]> = {
  'features/settings/cardRolesModel.ts': [{ spec: '@/features/document', typeOnly: true }],
  'features/settings/SettingsTab.vue': [{ spec: '@/features/ai' }, { spec: '@/features/document', typeOnly: true }],
  'features/ai/AiTab.vue': [{ spec: '../settings/SettingsTab.vue' }],
  'features/ai/AiInvocations.vue': [{ spec: '@/features/project', typeOnly: true }, { spec: '@/features/ai' }],
  'features/ai/useAiInvocations.ts': [{ spec: '@/features/project/aiInvocationsApi' }, { spec: '@/features/project', typeOnly: true }],
}

// The exact edges to a pure shared module that the settings feature may import; sharedPureViolations holds each module pure.
export const SHARED_PURE_IMPORTS: Record<string, readonly string[]> = {
  'features/settings/cardRolesModel.ts': ['@shared/utils/reviewCountChoices'],
  'features/settings/settingsModel.ts': ['@shared/utils/reviewCountChoices'],
  'features/settings/useSettingsFieldText.ts': ['@shared/utils/reviewCountChoices'],
}

// Q&A state, windows and strings, and the gate settings summary live outside the Designer so notifications and Git use
// them without it, and the settings windows are opened through core/overlay; the tab keeps these edges.
const MOVED_OUT_IMPORTS: Record<string, readonly { spec: string; typeOnly?: boolean }[]> = {
  'features/qna/QnaTab.vue': [{ spec: '@/features/qna/QnaWindows.vue' }, { spec: '@/features/qna/qnaModel' }, { spec: '@/features/qna/useQna' }, { spec: '@/features/qna/useQnaWindows' }],
  'features/qna/register.ts': [{ spec: '@/features/qna/QnaWindowHost.vue' }, { spec: '@/features/qna/useQna' }],
  'features/gateCard/GateSlots.vue': [{ spec: '@/features/gate/GateSettingsSummary.vue' }],
  'features/settings/SettingsTab.vue': [{ spec: '@/core/overlay/settingsWindows' }],
}

// ---------------------------------------------------------------- reading

const read = (file: string) => readFileSync(file, 'utf8')
const isDir = (path: string) => existsSync(path) && statSync(path).isDirectory()
const list = (dir: string) => (isDir(dir) ? readdirSync(dir).sort() : [])
const slashes = (path: string) => path.replace(/\\/g, '/')

/** .ts / .vue files under a folder, recursively. */
function sourceFiles(dir: string): string[] {
  return list(dir).flatMap((name) => {
    const full = join(dir, name)
    if (isDir(full)) return sourceFiles(full)
    return /\.(ts|vue)$/.test(name) ? [full] : []
  })
}

/** `path` is `root` or lies under it. */
function inside(root: string, path: string): boolean {
  const rel = relative(root, path)
  return rel === '' || (!rel.startsWith('..') && !isAbsolute(rel))
}

/** Feature folder names under `<root>/features/`. */
export function featureFolders(root: string): string[] {
  return list(join(root, 'features')).filter((name) => isDir(join(root, 'features', name)))
}

function ruleLines(code: string, label: string, src: string, rule: ImportRule): string[] {
  const out: string[] = []
  for (const { spec, typeOnly } of importRefs(src)) {
    const ok = rule.allowed.some((allowed) => (allowed instanceof RegExp ? allowed.test(spec) : allowed.re.test(spec) && typeOnly))
    const composition = [...(ROLE_COMPOSITION_IMPORTS[label] ?? []), ...(MOVED_OUT_IMPORTS[label] ?? [])].some((edge) => edge.spec === spec && (!edge.typeOnly || typeOnly))
      || (SHARED_PURE_IMPORTS[label] ?? []).includes(spec)
    if ((!ok || rule.forbidden?.test(spec)) && !composition) out.push(`${code} ${label}: import '${spec}'`)
  }
  const body = rule.body ? src.match(rule.body) : null
  if (body) out.push(`${code} ${label}: uses '${body[0]}'`)
  return out
}

// ---------------------------------------------------------------- the checks

/** B1, B2 and B7 (parts) for an Inspector root. */
export function frameViolations(root: string): string[] {
  const out: string[] = []
  for (const name of list(root)) if (!ROOT_ENTRIES.includes(name) && !ROOT_NON_SOURCE.includes(name)) out.push(`B1 ${name}: not an Inspector root entry`)
  for (const name of FRAME_FILES) {
    if (existsSync(join(root, name))) out.push(...ruleLines('B2', name, read(join(root, name)), FRAME_RULE))
  }
  for (const name of list(join(root, 'parts'))) {
    const label = `parts/${name}`
    if (isDir(join(root, 'parts', name))) out.push(`B7 ${label}: parts holds no folder`)
    else out.push(...ruleLines('B7', label, read(join(root, 'parts', name)), PARTS_RULE))
  }
  return out
}

/** B3, B6, B7 (*Model.ts) and B8 for one feature folder. */
export function featureViolations(root: string, key: string): string[] {
  const out: string[] = []
  const dir = join(root, 'features', key)
  const others = featureFolders(root).filter((name) => name !== key)
  for (const required of ['register.ts', 'messages.ts']) {
    if (!existsSync(join(dir, required))) out.push(`B3 features/${key}: no ${required}`)
  }
  for (const name of list(dir)) {
    const label = `features/${key}/${name}`
    if (isDir(join(dir, name))) {
      // The test spec feature owns these five windows and two local helpers; every nested file is checked rather than
      // exempting a whole sub-tree.
      if (key === 'testSpec' && name === 'windows') {
        const allowed = /^(ScenarioWindow|CaseWindow|RemarkWindow|ReportWindow|FollowWindow)\.vue$|^(scenarioWindowModel|reportWindowModel)\.ts$/
        const rule: ImportRule = { allowed: [/^vue$/, /^vue-i18n$/, /^@\/components\/(ui|inspector)\/[A-Za-z]+(\.vue)?$/,
          /^@\/features\/(document|documentWindow)$/, /^\.\/((scenario|report)WindowModel)$/,
          /^\.\.\/(useTestCard|testCardSession|testSpecModel)$/, /^\.\.\/\.\.\/\.\.\/parts\/[A-Za-z]+(\.vue)?$/,
          { re: /^\.\.\/\.\.\/\.\.\/inspectorTarget$/, typeOnly: true }], forbidden: /^@shared\/|^pinia$|^axios$|^vue-router$/, body: BODY_IO }
        for (const child of list(join(dir, name))) {
          const file = join(dir, name, child)
          if (isDir(file) || !allowed.test(child)) out.push(`B8 ${label}/${child}: not a test card window file`)
          else out.push(...ruleLines('B8', `${label}/${child}`, read(file), rule))
        }
      } else out.push(`B8 ${label}: a feature folder holds no sub-folder`)
      continue
    }
    const src = read(join(dir, name))
    for (const { spec } of importRefs(src)) {
      const sibling = /^\.\.\/([A-Za-z]+)\//.exec(spec)?.[1] ?? /inspector\/features\/([A-Za-z]+)/.exec(spec)?.[1]
      const sharedTestSession = (key === 'testSpec' && name === 'testCardSession.ts' && /^\.\.\/settings\/(cardSettingsModel|useCardSettings)$/.test(spec))
        || (key === 'settings' && name === 'SettingsTab.vue' && spec === '../testSpec/useTestCard')
      // The AI tab composes the settings panel's AI mode; no other sibling edge is opened.
      const sharedAiPanel = key === 'ai' && name === 'AiTab.vue' && spec === '../settings/SettingsTab.vue'
      if (sibling && others.includes(sibling) && !sharedTestSession && !sharedAiPanel) out.push(`B6 ${label}: imports feature '${sibling}'`)
    }
    const kind = FEATURE_RULES.find((candidate) => candidate.file.test(name))
    if (!kind) {
      out.push(`B8 ${label}: not a feature file kind (register / messages / *Model.ts / use*.ts / *.vue)`)
      continue
    }
    out.push(...ruleLines(kind.kind === 'model' ? 'B7' : 'B8', label, src, kind.rule))
    const transport = B9_FILE.test(name) ? src.match(B9_TRANSPORT) : null
    if (transport) out.push(`B9 ${label}: uses '${transport[0]}'`)
  }
  return out
}

/**
 * B10: every Designer file reaches features/document only through `@/features/document`: a deep alias and any relative path
 * into the folder are violations. `features` is a src/features root.
 */
export function documentImportViolations(features: string): string[] {
  const designer = join(features, 'designer')
  const document = join(features, 'document')
  const out: string[] = []
  for (const file of sourceFiles(designer)) {
    for (const spec of moduleSpecifiers(read(file))) {
      const target = spec.startsWith('.') ? resolve(dirname(file), spec) : null
      const deep = /^@\/features\/document\//.test(spec) || (target !== null && inside(document, target))
      if (deep) out.push(`B10 ${slashes(relative(features, file))}: import '${spec}'`)
    }
  }
  return out
}

/** B11: features/document imports the shared transport and its own files only, holds no screen, and its index holds `export *` lines only. */
export function documentFeatureViolations(document: string): string[] {
  const out: string[] = []
  for (const file of sourceFiles(document)) {
    const label = `document/${slashes(relative(document, file))}`
    if (file.endsWith('.vue')) out.push(`B11 ${label}: features/document holds no screen`)
    for (const spec of moduleSpecifiers(read(file))) {
      const own = spec.startsWith('.') && inside(document, resolve(dirname(file), spec))
      if (!own && !DOCUMENT_SHARED.test(spec)) out.push(`B11 ${label}: import '${spec}'`)
    }
  }
  const index = join(document, 'index.ts')
  if (!existsSync(index)) return [...out, 'B11 document/index.ts: missing']
  for (const line of read(index).split(/\r?\n/).map((text) => text.trim())) {
    if (line && !line.startsWith('//') && !DOCUMENT_INDEX_LINE.test(line)) out.push(`B11 document/index.ts: '${line}' is not an export * line`)
  }
  return out
}

/**
 * B15: the Inspector opens no browser tab: `window.open` (or `globalThis.open` / `self.open`) nowhere under an Inspector
 * root, openDocument.ts included; and openDocument.ts, when it is there, opens the in-tab document window.
 */
export function windowOpenViolations(root: string): string[] {
  const out = new Set<string>()
  for (const file of sourceFiles(root)) {
    if (WINDOW_OPEN.test(read(file))) out.add(`B15 ${slashes(relative(root, file))}: opens a browser tab`)
  }
  const opener = join(root, OPEN_DOCUMENT_FILE)
  if (existsSync(opener) && !OPENS_DOCUMENT_WINDOW.test(read(opener))) out.add(`B15 ${OPEN_DOCUMENT_FILE}: does not open the document window`)
  return [...out]
}

/** B16: each shared module a SHARED_PURE_IMPORTS edge reaches exists, imports nothing and does no input or output. `srcRoot` is a src root. */
export function sharedPureViolations(srcRoot: string): string[] {
  const out: string[] = []
  for (const spec of new Set(Object.values(SHARED_PURE_IMPORTS).flat())) {
    const file = join(srcRoot, 'shared', `${spec.replace(/^@shared\//, '')}.ts`)
    if (!existsSync(file)) {
      out.push(`B16 ${spec}: missing`)
      continue
    }
    const src = read(file)
    for (const own of moduleSpecifiers(src)) out.push(`B16 ${spec}: import '${own}'`)
    const body = src.match(SHARED_PURE_IO) ?? src.match(BODY_IO)
    if (body) out.push(`B16 ${spec}: uses '${body[0]}'`)
  }
  return out
}

/** Every file-level violation of an Inspector root. */
export function boundaryViolations(root: string): string[] {
  return [...frameViolations(root), ...featureFolders(root).flatMap((key) => featureViolations(root, key))]
}

/** B14: every feature file of an Inspector root: no call or template handler named after an undecided feature. */
export function undecidedViolations(root: string): string[] {
  const out = new Set<string>()
  for (const key of featureFolders(root)) {
    const dir = join(root, 'features', key)
    for (const name of list(dir)) {
      if (isDir(join(dir, name)) || !/\.(ts|vue)$/.test(name)) continue
      const label = `features/${key}/${name}`
      const src = read(join(dir, name)).replace(COMMENTS, '$1')
      for (const call of src.matchAll(UNDECIDED_CALL)) if (!SCOPE_APIS.includes(call[1]!) && UNDECIDED_MARKER.test(call[1]!)) out.add(`B14 ${label}: calls '${call[1]}('`)
      for (const handler of src.matchAll(UNDECIDED_HANDLER)) if (UNDECIDED_MARKER.test(handler[1]!)) out.add(`B14 ${label}: handler '${handler[1]}'`)
    }
  }
  return [...out]
}

/** The distinct rule codes of the violation lines, sorted. */
export const violationCodes = (violations: readonly string[]): string[] => [...new Set(violations.map((line) => line.split(' ')[0]!))].sort()

// ---------------------------------------------------------------- the registry

const keyPaths = (value: unknown, prefix = ''): string[] =>
  value && typeof value === 'object'
    ? Object.entries(value as Record<string, unknown>).flatMap(([key, child]) => [`${prefix}${key}`, ...keyPaths(child, `${prefix}${key}.`)])
    : []

/** The register.ts modules of the real feature folders, as the registry collects them. */
export function realRegistrationModules(): Record<string, unknown> {
  return import.meta.glob('/src/features/designer/inspector/features/*/register.ts', { eager: true })
}

/** B4, B5 (the registry contract) and B12 (the same message keys in ko, en and ja) for collected register.ts modules. */
export async function registryViolations(modules: Record<string, unknown>): Promise<string[]> {
  const registry = await import('@/features/designer/inspector/inspectorRegistry')
  const out = registry.registrationViolations(modules).map((line) => `B4/B5 ${line}`)
  for (const [path, module] of Object.entries(modules)) {
    const folder = /features\/([^/]+)\/register\.ts$/.exec(path)?.[1] ?? path
    const entry = (module as { default?: { key?: unknown; messages?: Record<string, unknown> } }).default
    if (!entry) continue
    const messages = entry.messages ?? {}
    const ko = keyPaths(messages.ko).sort()
    for (const locale of ['en', 'ja']) {
      if (JSON.stringify(keyPaths(messages[locale]).sort()) !== JSON.stringify(ko)) out.push(`B12 features/${folder}: ${locale} keys differ from ko`)
    }
  }
  return out
}

/** B13 judgment: the registry keys equal the feature folders that have a register.ts, and the module glob found one per folder. */
export function registryFolderViolations(folders: readonly string[], keys: readonly string[], globbed: number): string[] {
  const out: string[] = []
  for (const key of folders) if (!keys.includes(key)) out.push(`B13 features/${key}: has a register.ts but is not in the registry`)
  for (const key of keys) if (!folders.includes(key)) out.push(`B13 ${key}: is in the registry but has no feature folder with a register.ts`)
  if (globbed !== folders.length) out.push(`B13 the module glob found ${globbed} register.ts files, the folders have ${folders.length}`)
  return out
}

/** B13: the module registry holds exactly the feature folders that have a register.ts. */
export async function registryHoldsFeatureFolders(root: string): Promise<string[]> {
  const registry = await import('@/features/designer/inspector/inspectorRegistry')
  const folders = featureFolders(root).filter((key) => existsSync(join(root, 'features', key, 'register.ts')))
  const keys = registry.inspectorRegistry.entries.map((entry) => entry.key).sort()
  return registryFolderViolations(folders, keys, Object.keys(realRegistrationModules()).length)
}
