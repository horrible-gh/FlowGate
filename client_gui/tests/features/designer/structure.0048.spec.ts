import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, isAbsolute, join, relative, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// The registry module checks the real registrations when it loads and throws on a broken one.
// It is loaded here (not imported at the top) so that the file-level checks still report.
type RegistryModule = typeof import('@/features/designer/inspector/inspectorRegistry')
let registry: RegistryModule | null = null
let registryLoadError: unknown = null
try {
  registry = await import('@/features/designer/inspector/inspectorRegistry')
} catch (error) {
  registryLoadError = error
}

function loadedRegistry(): RegistryModule {
  if (!registry) throw registryLoadError
  return registry
}

// source-level guards of the bottom Inspector structure.
// Data driven: the rule tables below are applied to every folder found under
// `inspector/features/`, so a new feature folder is checked without editing this spec. The
// checks are functions of a root (an Inspector folder, or a fixture shaped like one) returning
// the violations, run on the real source (expect none) and on the boundary fixtures under
// fixtures/structure0048/ (expect them to be caught). Owned by the earlier implementation; the earlier implementation / the earlier implementation add B9~B11 / B15
// once, feature sets never edit it.
// B8 lets composables use `@/features/document` and `useInspectorResource`;
// B9 (no transport in feature screens / declarations), B10 (the Designer reaches features/document
// only through its index) and B11 (features/document reaches only the shared transport and its own
// files; its index is `export *` lines) — checked on src/features and on fixtures/structure0048/document.
// B15 (`window.open` only in openDocument.ts and only with 'noopener', the earlier implementation /
// §9.5) — checked on the Inspector root and on fixtures/structure0048/open.
// B15 now says the Inspector opens no browser tab at all — a document opens in the
// in-tab document window through openDocument.ts; the 'noopener' reading and its fixtures are gone.

const SRC = resolve(__dirname, '../../../src')
const FEATURES_ROOT = join(SRC, 'features')
const INSPECTOR = join(SRC, 'features/designer/inspector')
const FIXTURES = join(__dirname, 'fixtures/structure0048')

// --- Rule tables ---------------------------------------------------------------------------------

/** B1 — what may sit directly in inspector/ (D#1 §2.5). Not yet created entries may be missing. */
const ROOT_ENTRIES = [
  'DesignerInspector.vue',
  'InspectorHeader.vue',
  'inspectorTabs.ts',
  'inspectorRegistry.ts',
  'inspectorTarget.ts',
  'inspectorHost.ts',
  'useInspectorResource.ts',
  'openDocument.ts',
  'parts',
  'features',
]

/** B1 — not source: the folder's ignore rule that keeps parts/ tracked against the root `parts/` rule. */
const ROOT_NON_SOURCE = ['.gitignore']

const FRAME_FILES = ['DesignerInspector.vue', 'InspectorHeader.vue', 'inspectorTabs.ts']

const UI = (depth: number) => new RegExp(`^${'\\.\\./'.repeat(depth)}components/ui/[A-Za-z]+\\.vue$`)
// F91-3: the inspector parts shared outside the Designer (Q&A windows, AI settings) live in components/inspector/.
const SHARED_PARTS = (depth: number) => new RegExp(`^${'\\.\\./'.repeat(depth)}components/inspector/[A-Za-z]+\\.vue$`)
const OWN = /^\.\/[A-Za-z]+(\.vue)?$/
const API_STORE = /^@shared\/|^@\/features\/|^pinia$|^axios$|^vue-router$/
const BODY_IO = /fetch\(|\baxios\b|defineStore|useProjectStore|localStorage|sessionStorage/

interface ImportRule {
  /** Allowed import specifiers. `typeOnly` ones must be `import type`. */
  allowed: readonly (RegExp | { re: RegExp; typeOnly: true })[]
  /** Forbidden import specifiers (reported even when also allowed). */
  forbidden?: RegExp
  /** Forbidden source text. */
  body?: RegExp
}

/** B2 — the Frame: the 0036 allow list (own files cover registry / target / host), no feature, parts, API, store. */
const FRAME_RULE: ImportRule = {
  allowed: [/^vue$/, /^vue-i18n$/, UI(3), OWN, /^\.\.\/\.\.\/palette\/flowNodeKinds$/, /^\.\.\/center\/graph\/flowGraph$/],
  forbidden: /^\.\/(features|parts)\/|^@shared\/|^@\/features\/|^pinia$|^axios$|^vue-router$|designerCenterSession|\/shell\//,
  body: /fetch\(|localStorage|sessionStorage|defineStore/,
}

/** B7 — parts: display only. */
const PARTS_RULE: ImportRule = {
  allowed: [/^vue$/, /^vue-i18n$/, UI(4), SHARED_PARTS(4), OWN],
  forbidden: /^@shared\/|^@\/features\/|^pinia$|^axios$|^vue-router$|^\.\.\/features\//,
  body: BODY_IO,
}

/** B8 (with B7 for *Model.ts) — feature folder files by kind (D#1 §2.4). */
const FEATURE_RULES: readonly { kind: string; file: RegExp; rule: ImportRule }[] = [
  // The merge window list owns only modeless lifetime and card identity, never transport.
  { kind: 'windows', file: /^mergeWindows\.ts$/, rule: {
    allowed: [/^vue$/, OWN, { re: /^\.\.\/\.\.\/inspectorTarget$/, typeOnly: true }],
    forbidden: API_STORE, body: BODY_IO,
  } },
  // the shared test-card session composes the existing settings feature.
  { kind: 'session', file: /^testCardSession\.ts$/, rule: {
    allowed: [/^vue$/, OWN, /^\.\.\/settings\/(cardSettingsModel|useCardSettings)$/,
      /^\.\.\/\.\.\/(inspectorTarget|openDocument|useInspectorResource)$/, /^@\/features\/document$/],
    forbidden: /^@shared\/|^pinia$|^axios$|^vue-router$/,
  } },
  {
    kind: 'register',
    file: /^register\.ts$/,
    rule: { allowed: [OWN, { re: /^\.\.\/\.\.\/inspectorRegistry$/, typeOnly: true }], forbidden: API_STORE, body: BODY_IO },
  },
  { kind: 'messages', file: /^messages\.ts$/, rule: { allowed: [], body: BODY_IO } },
  {
    kind: 'model',
    file: /^[a-z][A-Za-z]*Model\.ts$/,
    rule: {
      allowed: [/^\.\/[A-Za-z]+Model$/, { re: /^\.\.\/\.\.\/inspectorTarget$/, typeOnly: true }],
      forbidden: /^vue$|^@shared\/|^@\/features\/|^pinia$|^axios$|^vue-router$/,
      body: BODY_IO,
    },
  },
  {
    kind: 'composable',
    file: /^use[A-Z][A-Za-z]*\.ts$/,
    rule: {
      allowed: [
        /^vue$/,
        OWN,
        /^\.\.\/\.\.\/(inspectorTarget|inspectorHost|openDocument|useInspectorResource)$/,
        /^@\/core\/auth\/currentUser$/,
        /^@\/features\/document$/,
      ],
      forbidden: /^@shared\/|^pinia$|^axios$|^vue-router$/,
      body: /\baxios\b|defineStore|localStorage|sessionStorage/,
    },
  },
  {
    kind: 'component',
    file: /^[A-Z][A-Za-z]*\.vue$/,
    rule: {
      allowed: [
        /^vue$/,
        /^vue-i18n$/,
        /^\.\.\/testSpec\/useTestCard$/,
        UI(5),
        SHARED_PARTS(5),
        OWN,
        /^\.\.\/\.\.\/parts\/[A-Za-z]+(\.vue)?$/,
        /^\.\.\/\.\.\/(inspectorTarget|inspectorHost|openDocument)$/,
      ],
      forbidden: API_STORE,
      body: BODY_IO,
    },
  },
]

/** B9 — feature files that only show or declare: no transport of their own. */
const B9_FILE = /^(register|messages)\.ts$|\.vue$/
const B9_TRANSPORT = /fetch\(|\baxios\b|@shared\/api\b/

/** B11 — what features/document may import besides its own files: the shared transport. */
// Shared request identity carries no feature dependency or state beyond this tab.
// flowgate.v02test.0090: the parser of the server's capability answer (a document carries its own).
const DOCUMENT_SHARED = /^@shared\/(api|apiErrors|canvasClient|permissions\/capabilities)$/
/** B11 — the one line kind of features/document/index.ts (comments and blank lines aside). */
const DOCUMENT_INDEX_LINE = /^export \* from '\.\/[A-Za-z/]+'$/

/** B15 — the one Inspector file every document open goes through; it opens the in-tab document window. */
const OPEN_DOCUMENT_FILE = 'openDocument.ts'
const OPENS_DOCUMENT_WINDOW = /^\s*import\s[^'"]*from\s*'@\/features\/documentWindow'/m
const WINDOW_OPEN = /\b(?:window|globalThis|self)\s*\.\s*open\s*\(/g

/**
 * B14 — undecided features. the earlier change: an undecided item may be named and
 * drawn — disabled, as the v7 screen shows it (0051-R §2.3) — but never operated: no feature file calls a
 * function, or wires a template handler, named after one. Comments are not source here.
 */
// flowgate.v02.0053 T#9: the header ✎ 메모 is decided (R0052 §2.6, 0053 T#9 — features/memo writes and opens the
// card's memo), so `memo` is no longer an undecided marker.
const UNDECIDED_MARKER = /expand|delegat|ai_delivery|tsc/i
const UNDECIDED_CALL = /(?<!function\s)(?<!\.)\b([A-Za-z_$][\w$]*)\s*\(/g
const UNDECIDED_HANDLER = /@(?:click|submit|change|input|keydown|keyup|update:[\w-]+)(?:\.[\w.]+)*="\s*([A-Za-z_$][\w$.]*)\s*"/g
const COMMENTS = /\/\*[\s\S]*?\*\/|<!--[\s\S]*?-->|(^|[^:'"`])\/\/[^\n]*/g

// 0113 D §6.2/§6.3: these exact composition edges reuse the account role control and the
// settings panel. Invocation DTOs use the project public type surface. Its runtime surface
// stays useProjectStore + ProjectDialog (project/publicSurface.spec.ts); only the history
// composable may read the existing project-owned invocation adapter. No transport,
// arbitrary external feature, Frame edge or sibling implementation is allowed. The settings
// model consumes DTO types only; it remains pure. Keep the boundary fixtures below unchanged.
const ROLE_COMPOSITION_IMPORTS: Record<string, readonly { spec: string; typeOnly?: boolean }[]> = {
  'features/settings/cardRolesModel.ts': [{ spec: '@/features/document', typeOnly: true }],
  'features/settings/SettingsTab.vue': [{ spec: '@/features/ai' }, { spec: '@/features/document', typeOnly: true }],
  'features/ai/AiTab.vue': [{ spec: '../settings/SettingsTab.vue' }],
  'features/ai/AiInvocations.vue': [{ spec: '@/features/project', typeOnly: true }, { spec: '@/features/ai' }],
  'features/ai/useAiInvocations.ts': [{ spec: '@/features/project/aiInvocationsApi' }, { spec: '@/features/project', typeOnly: true }],
}

// F91-3: Q&A state, windows and strings, and the gate settings summary moved out of the Designer
// (features/qna, features/gate) so notifications and Git use them without the Designer; the tab keeps these edges.
const MOVED_OUT_IMPORTS: Record<string, readonly { spec: string; typeOnly?: boolean }[]> = {
  'features/qna/QnaTab.vue': [{ spec: '@/features/qna/QnaWindows.vue' }, { spec: '@/features/qna/qnaModel' }, { spec: '@/features/qna/useQna' }, { spec: '@/features/qna/useQnaWindows' }],
  'features/qna/register.ts': [{ spec: '@/features/qna/QnaWindowHost.vue' }, { spec: '@/features/qna/useQna' }],
  'features/gateCard/GateSlots.vue': [{ spec: '@/features/gate/GateSettingsSummary.vue' }],
}

// --- Checks ----------------------------------------------------------------------------------------

const read = (file: string) => readFileSync(file, 'utf8')
const isDir = (path: string) => existsSync(path) && statSync(path).isDirectory()
const list = (dir: string) => (isDir(dir) ? readdirSync(dir).sort() : [])

interface ImportRef {
  spec: string
  typeOnly: boolean
}

function importsOf(src: string): ImportRef[] {
  const statics = [...src.matchAll(/^\s*import\s([^'"]*?)\s*(?:from\s*)?['"]([^'"]+)['"]/gm)].map((m) => ({
    spec: m[2],
    typeOnly: /^type\s/.test(m[1].trim()),
  }))
  const dynamics = [...src.matchAll(/\bimport\(\s*['"]([^'"]+)['"]\s*\)/g)].map((m) => ({ spec: m[1], typeOnly: false }))
  return [...statics, ...dynamics]
}

/** Module specifiers a file depends on: its imports and its `export … from` re-exports. */
function specifiersOf(src: string): string[] {
  const reexports = [...src.matchAll(/^\s*export\s[^'"]*?\sfrom\s*['"]([^'"]+)['"]/gm)].map((m) => m[1])
  return [...importsOf(src).map((ref) => ref.spec), ...reexports]
}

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

const slashes = (path: string) => path.replace(/\\/g, '/')

function ruleViolations(code: string, label: string, src: string, rule: ImportRule): string[] {
  const out: string[] = []
  for (const { spec, typeOnly } of importsOf(src)) {
    const ok = rule.allowed.some((allowed) => (allowed instanceof RegExp ? allowed.test(spec) : allowed.re.test(spec) && typeOnly))
    const roleComposition = [...(ROLE_COMPOSITION_IMPORTS[label] ?? []), ...(MOVED_OUT_IMPORTS[label] ?? [])].some(edge => edge.spec === spec && (!edge.typeOnly || typeOnly))
    if ((!ok || rule.forbidden?.test(spec)) && !roleComposition) out.push(`${code} ${label}: import '${spec}'`)
  }
  const body = rule.body ? src.match(rule.body) : null
  if (body) out.push(`${code} ${label}: uses '${body[0]}'`)
  return out
}

/** Feature folder names under `<root>/features/`. */
function featureFolders(root: string): string[] {
  return list(join(root, 'features')).filter((name) => isDir(join(root, 'features', name)))
}

/** B1, B2, B7 (parts) for an Inspector root. */
function frameViolations(root: string): string[] {
  const out: string[] = []
  for (const name of list(root)) if (!ROOT_ENTRIES.includes(name) && !ROOT_NON_SOURCE.includes(name)) out.push(`B1 ${name}: not an Inspector root entry`)
  for (const name of FRAME_FILES) {
    if (existsSync(join(root, name))) out.push(...ruleViolations('B2', name, read(join(root, name)), FRAME_RULE))
  }
  for (const name of list(join(root, 'parts'))) {
    const label = `parts/${name}`
    if (isDir(join(root, 'parts', name))) out.push(`B7 ${label}: parts holds no folder`)
    else out.push(...ruleViolations('B7', label, read(join(root, 'parts', name)), PARTS_RULE))
  }
  return out
}

/** B3, B6, B7 (*Model.ts), B8 for one feature folder. */
function featureViolations(root: string, key: string): string[] {
  const out: string[] = []
  const dir = join(root, 'features', key)
  const others = featureFolders(root).filter((name) => name !== key)
  for (const required of ['register.ts', 'messages.ts']) {
    if (!existsSync(join(dir, required))) out.push(`B3 features/${key}: no ${required}`)
  }
  for (const name of list(dir)) {
    const label = `features/${key}/${name}`
    if (isDir(join(dir, name))) {
      // explicitly owns these five windows and two local helpers.
      // Check every nested file rather than exempting an arbitrary sub-tree.
      if (key === 'testSpec' && name === 'windows') {
        // F81: no instruction (Brief) window; the modeless remark window joins the scenario / case / report / follow ones.
        const allowed = /^(ScenarioWindow|CaseWindow|RemarkWindow|ReportWindow|FollowWindow)\.vue$|^(scenarioWindowModel|reportWindowModel)\.ts$/
        const rule: ImportRule = { allowed: [/^vue$/, /^vue-i18n$/, /^@\/components\/(ui|inspector)\/[A-Za-z]+(\.vue)?$/,
          /^@\/features\/(document|documentWindow)$/, /^\.\/((scenario|report)WindowModel)$/,
          /^\.\.\/(useTestCard|testCardSession|testSpecModel)$/, /^\.\.\/\.\.\/\.\.\/parts\/[A-Za-z]+(\.vue)?$/,
          { re: /^\.\.\/\.\.\/\.\.\/inspectorTarget$/, typeOnly: true }], forbidden: /^@shared\/|^pinia$|^axios$|^vue-router$/, body: BODY_IO }
        for (const child of list(join(dir, name))) {
          const file = join(dir, name, child)
          if (isDir(file) || !allowed.test(child)) out.push(`B8 ${label}/${child}: not a test card window file`)
          else out.push(...ruleViolations('B8', `${label}/${child}`, read(file), rule))
        }
      } else out.push(`B8 ${label}: a feature folder holds no sub-folder`)
      continue
    }
    const src = read(join(dir, name))
    for (const { spec } of importsOf(src)) {
      const sibling = /^\.\.\/([A-Za-z]+)\//.exec(spec)?.[1] ?? /inspector\/features\/([A-Za-z]+)/.exec(spec)?.[1]
      const sharedTestSession = (key === 'testSpec' && name === 'testCardSession.ts' && /^\.\.\/settings\/(cardSettingsModel|useCardSettings)$/.test(spec))
        || (key === 'settings' && name === 'SettingsTab.vue' && spec === '../testSpec/useTestCard')
      // 0113: AI tab composes the settings panel's AI mode; no other sibling edge is opened.
      const sharedAiPanel = key === 'ai' && name === 'AiTab.vue' && spec === '../settings/SettingsTab.vue'
      if (sibling && others.includes(sibling) && !sharedTestSession && !sharedAiPanel) out.push(`B6 ${label}: imports feature '${sibling}'`)
    }
    const kind = FEATURE_RULES.find((candidate) => candidate.file.test(name))
    if (!kind) {
      out.push(`B8 ${label}: not a feature file kind (register / messages / *Model.ts / use*.ts / *.vue)`)
      continue
    }
    out.push(...ruleViolations(kind.kind === 'model' ? 'B7' : 'B8', label, src, kind.rule))
    const transport = B9_FILE.test(name) ? src.match(B9_TRANSPORT) : null
    if (transport) out.push(`B9 ${label}: uses '${transport[0]}'`)
  }
  return out
}

/**
 * B10 — every Designer file reaches features/document only through `@/features/document`: a deep alias
 * and any relative path into the folder (its root, its index or a file in it) are violations. `features` = a src/features root.
 */
function documentImportViolations(features: string): string[] {
  const designer = join(features, 'designer')
  const document = join(features, 'document')
  const out: string[] = []
  for (const file of sourceFiles(designer)) {
    for (const spec of specifiersOf(read(file))) {
      const target = spec.startsWith('.') ? resolve(dirname(file), spec) : null
      const deep = /^@\/features\/document\//.test(spec) || (target !== null && inside(document, target))
      if (deep) out.push(`B10 ${slashes(relative(features, file))}: import '${spec}'`)
    }
  }
  return out
}

/**
 * B11 — features/document imports the shared transport and its own files only, holds no screen,
 * and its index holds `export *` lines only.
 */
function documentFeatureViolations(document: string): string[] {
  const out: string[] = []
  for (const file of sourceFiles(document)) {
    const label = `document/${slashes(relative(document, file))}`
    if (file.endsWith('.vue')) out.push(`B11 ${label}: features/document holds no screen`)
    for (const spec of specifiersOf(read(file))) {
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
 * B15 — the Inspector opens no browser tab: `window.open` (or `globalThis.open` /
 * `self.open`) nowhere under an Inspector root, openDocument.ts included; and openDocument.ts, when it is
 * there, opens the in-tab document window (`@/features/documentWindow`).
 */
function windowOpenViolations(root: string): string[] {
  const out = new Set<string>()
  for (const file of sourceFiles(root)) {
    const label = slashes(relative(root, file))
    if (WINDOW_OPEN.test(read(file))) out.add(`B15 ${label}: opens a browser tab`)
    WINDOW_OPEN.lastIndex = 0
  }
  const opener = join(root, OPEN_DOCUMENT_FILE)
  if (existsSync(opener) && !OPENS_DOCUMENT_WINDOW.test(read(opener))) out.add(`B15 ${OPEN_DOCUMENT_FILE}: does not open the document window`)
  return [...out]
}

/** Every file-level violation of an Inspector root. */
function boundaryViolations(root: string): string[] {
  return [...frameViolations(root), ...featureFolders(root).flatMap((key) => featureViolations(root, key))]
}

const keyPaths = (value: unknown, prefix = ''): string[] =>
  value && typeof value === 'object'
    ? Object.entries(value as Record<string, unknown>).flatMap(([key, child]) => [`${prefix}${key}`, ...keyPaths(child, `${prefix}${key}.`)])
    : []

/** B4 / B5 (registry contract), B12 (same keys in ko / en / ja). */
function registryViolations(modules: Record<string, unknown>): string[] {
  const out = loadedRegistry().registrationViolations(modules).map((line) => `B4/B5 ${line}`)
  for (const [path, module] of Object.entries(modules)) {
    const folder = /features\/([^/]+)\/register\.ts$/.exec(path)?.[1] ?? path
    const entry = (module as { default?: { key?: unknown; messages?: Record<string, unknown> } }).default
    if (!entry) continue
    const messages = entry.messages ?? {}
    const ko = keyPaths(messages.ko).sort()
    for (const locale of ['en', 'ja']) {
      const other = keyPaths(messages[locale]).sort()
      if (JSON.stringify(other) !== JSON.stringify(ko)) out.push(`B12 features/${folder}: ${locale} keys differ from ko`)
    }
  }
  return out
}

/** B14 — every feature file of an Inspector root: no call or template handler named after an undecided feature. */
function undecidedViolations(root: string): string[] {
  const out = new Set<string>()
  for (const key of featureFolders(root)) {
    const dir = join(root, 'features', key)
    for (const name of list(dir)) {
      if (isDir(join(dir, name)) || !/\.(ts|vue)$/.test(name)) continue
      const label = `features/${key}/${name}`
      const src = read(join(dir, name)).replace(COMMENTS, '$1')
      for (const call of src.matchAll(UNDECIDED_CALL)) if (call[1] !== 'effectScope' && UNDECIDED_MARKER.test(call[1])) out.add(`B14 ${label}: calls '${call[1]}('`)
      for (const handler of src.matchAll(UNDECIDED_HANDLER)) if (UNDECIDED_MARKER.test(handler[1])) out.add(`B14 ${label}: handler '${handler[1]}'`)
    }
  }
  return [...out]
}

const codes = (violations: string[]) => [...new Set(violations.map((line) => line.split(' ')[0]))].sort()

// --- Real source ----------------------------------------------------------------------------------

const FEATURES = featureFolders(INSPECTOR)
const REAL_MODULES = import.meta.glob('../../../src/features/designer/inspector/features/*/register.ts', { eager: true })

describe('features/designer/inspector structure (flowgate.v02.0048)', () => {
  it('B1 / B2 / B7: the root holds only the D#1 §2.5 entries; the Frame and parts stay free of features, API and store', () => {
    expect(frameViolations(INSPECTOR)).toEqual([])
  })

  it.each(FEATURES.length ? FEATURES : ['(no feature folder yet)'])('B3 / B6 / B7 / B8 / B9: feature folder %s', (key) => {
    if (!FEATURES.length) {
      expect(isDir(join(INSPECTOR, 'features')) ? featureFolders(INSPECTOR) : []).toEqual([])
      return
    }
    expect(featureViolations(INSPECTOR, key)).toEqual([])
  })

  it('B4 / B5 / B12: the registrations keep the contract and the three locales', () => {
    expect(registryViolations(REAL_MODULES)).toEqual([])
  })

  it('B14: an undecided feature may be named and drawn, but no feature file calls or wires an operation named after one', () => {
    expect(undecidedViolations(INSPECTOR)).toEqual([])
  })

  it('B10: the Designer imports features/document only through @/features/document', () => {
    expect(documentImportViolations(FEATURES_ROOT)).toEqual([])
  })

  it('B11: features/document reaches only the shared transport and its own files; its index is export * lines', () => {
    expect(documentFeatureViolations(join(FEATURES_ROOT, 'document'))).toEqual([])
  })

  it('B15: the Inspector opens no browser tab; openDocument.ts opens the in-tab document window', () => {
    expect(windowOpenViolations(INSPECTOR)).toEqual([])
    expect(existsSync(join(INSPECTOR, OPEN_DOCUMENT_FILE))).toBe(true)
  })

  it('B13: the module registry (import.meta.glob) holds exactly the feature folders with a register.ts', () => {
    const folders = FEATURES.filter((key) => existsSync(join(INSPECTOR, 'features', key, 'register.ts')))
    expect(loadedRegistry().inspectorRegistry.entries.map((entry) => entry.key).sort()).toEqual(folders)
    expect(Object.keys(REAL_MODULES).length).toBe(folders.length)
  })
})

// --- Boundary fixtures: the checks must fail on them --------------------------------------------

const REGISTRY_FIXTURE = import.meta.glob('./fixtures/structure0048/registry/features/*/register.ts', { eager: true })

describe('structure.0048 checks catch boundary violations (fixtures/structure0048)', () => {
  it('a clean fixture with every feature file kind passes', () => {
    expect(boundaryViolations(join(FIXTURES, 'clean'))).toEqual([])
  })

  it('the boundary fixture fails with each violation named', () => {
    const violations = boundaryViolations(join(FIXTURES, 'boundary'))
    expect(violations).toEqual(
      expect.arrayContaining([
        'B1 stray.ts: not an Inspector root entry',
        "B2 DesignerInspector.vue: import '@/features/project'",
        "B2 DesignerInspector.vue: import './parts/StatusChip.vue'",
        "B2 DesignerInspector.vue: uses 'fetch('",
        "B7 parts/BadPart.vue: import '@shared/api'",
        "B6 features/alpha/AlphaTab.vue: imports feature 'beta'",
        "B8 features/alpha/AlphaTab.vue: import '../beta/betaModel'",
        "B7 features/beta/betaModel.ts: import 'vue'",
        "B7 features/beta/betaModel.ts: import '@/features/document'",
        'B3 features/gamma: no register.ts',
        "B8 features/delta/useDelta.ts: import '@/features/project'",
        'B8 features/delta/nested: a feature folder holds no sub-folder',
        'B8 features/delta/deltaStore.ts: not a feature file kind (register / messages / *Model.ts / use*.ts / *.vue)',
        "B8 features/epsilon/register.ts: import '../../inspectorRegistry'",
      ]),
    )
    expect(codes(violations)).toEqual(['B1', 'B2', 'B3', 'B6', 'B7', 'B8'])
    // The type-only registry import of the same register.ts is allowed.
    expect(violations.filter((line) => line.startsWith('B8 features/epsilon/register.ts'))).toHaveLength(1)
  })

  it('the document fixtures: a clean Designer + features/document passes; each B9 / B10 / B11 violation is named', () => {
    const clean = join(FIXTURES, 'document/clean')
    expect(boundaryViolations(join(clean, 'designer/inspector'))).toEqual([])
    expect(documentImportViolations(clean)).toEqual([])
    expect(documentFeatureViolations(join(clean, 'document'))).toEqual([])

    const boundary = join(FIXTURES, 'document/boundary')
    const feature = boundaryViolations(join(boundary, 'designer/inspector'))
    expect(feature).toEqual(
      expect.arrayContaining([
        "B9 features/zeta/ZetaTab.vue: uses 'axios'",
        "B9 features/zeta/register.ts: uses '@shared/api'",
        "B9 features/zeta/messages.ts: uses 'fetch('",
        "B8 features/zeta/useZeta.ts: import '@/features/document/api/qa'",
      ]),
    )
    expect(codes(feature)).toEqual(['B8', 'B9'])
    expect(documentImportViolations(boundary).sort()).toEqual([
      "B10 designer/center/peek.ts: import '../../document/api/review'",
      "B10 designer/center/rootPeek.ts: import '../../document'",
      "B10 designer/inspector/features/zeta/useZeta.ts: import '@/features/document/api/qa'",
    ])
    expect(documentFeatureViolations(join(boundary, 'document')).sort()).toEqual([
      'B11 document/DocumentCard.vue: features/document holds no screen',
      "B11 document/api/attachments.ts: import 'axios'",
      "B11 document/api/qa.ts: import '@/features/project'",
      "B11 document/api/qa.ts: import 'vue'",
      "B11 document/api/review.ts: import '../../designer/inspector/inspectorTarget'",
      "B11 document/index.ts: 'export * from 'vue'' is not an export * line",
      "B11 document/index.ts: 'export { documentRead } from './api/document'' is not an export * line",
      "B11 document/index.ts: import 'vue'",
    ])
  })

  it('the open fixtures: openDocument.ts opening the document window passes; any browser tab is named, openDocument.ts included', () => {
    expect(windowOpenViolations(join(FIXTURES, 'open/clean'))).toEqual([])
    expect(windowOpenViolations(join(FIXTURES, 'open/boundary')).sort()).toEqual([
      'B15 features/omega/useOmega.ts: opens a browser tab',
      'B15 openDocument.ts: does not open the document window',
      'B15 openDocument.ts: opens a browser tab',
      'B15 parts/LinkPart.vue: opens a browser tab',
    ])
  })

  it('the registry fixture fails on key, order, value sets and locales — not on naming an undecided feature', () => {
    const violations = registryViolations(REGISTRY_FIXTURE)
    expect(violations).toEqual(
      expect.arrayContaining([
        "B4/B5 features/two: key 'one' differs from the folder name",
        "B4/B5 features/two: key 'one' is already registered by features/one",
        'B4/B5 features/two: order 10 is already used by features/one',
        "B4/B5 features/three: ownerships has unknown value 'legacy'",
        "B4/B5 features/three: docTypes 'WP' is not a type of cardKinds [test]",
        'B12 features/one: ja keys differ from ko',
      ]),
    )
    expect(codes(violations)).toEqual(['B12', 'B4/B5'])
  })

  it('the registry fixture: a call or a template handler named after an undecided feature is a B14 violation; naming it is not', () => {
    expect(undecidedViolations(join(FIXTURES, 'registry')).sort()).toEqual([
      "B14 features/one/useOne.ts: calls 'delegateSave('",
      "B14 features/tscRunner/TscRunnerTab.vue: handler 'startTsc'",
      "B14 features/tscRunner/useTscRunner.ts: calls 'tscRun('",
    ])
  })
})
