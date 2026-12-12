import { describe, expect, it } from 'vitest'
import { resolve } from 'node:path'
import { fakeTree } from '@testkit/rules/fakeTree'
import {
  boundaryDocumentFeatures, boundaryInspector, boundaryOpenInspector, brokenRegistrations, cleanDocumentFeatures, cleanInspector,
  cleanOpenInspector, undecidedInspector,
} from '@testkit/rules/inspectorFixtures'
import {
  boundaryViolations, documentFeatureViolations, documentImportViolations, featureFolders, registryFolderViolations, registryViolations,
  sharedPureViolations, undecidedViolations, violationCodes, windowOpenViolations,
} from '@testkit/rules/inspectorRules'

const treeOf = (files: Record<string, string>) => fakeTree({ src: files }).roots.srcRoot

describe('inspector structure rules catch boundary violations', () => {
  it('passes a clean tree with every feature file kind', () => {
    expect(boundaryViolations(treeOf(cleanInspector()))).toEqual([])
  })

  it('names each violation of the boundary tree', () => {
    const violations = boundaryViolations(treeOf(boundaryInspector()))
    expect(violations).toEqual(expect.arrayContaining([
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
    ]))
    expect(violationCodes(violations)).toEqual(['B1', 'B2', 'B3', 'B6', 'B7', 'B8'])
    // The type-only registry import of the same registration file is allowed.
    expect(violations.filter((line) => line.startsWith('B8 features/epsilon/register.ts'))).toHaveLength(1)
  })

  const settingsTree = (files: Record<string, string>) => treeOf({ 'features/settings/register.ts': '', 'features/settings/messages.ts': '', ...files })
  const SHARED_IMPORT = "import { REVIEW_COUNT_HIDDEN } from '@shared/utils/reviewCountChoices'\n"

  it('passes the exact shared pure edges of the settings feature', () => {
    expect(boundaryViolations(settingsTree({
      'features/settings/cardRolesModel.ts': SHARED_IMPORT,
      'features/settings/settingsModel.ts': SHARED_IMPORT,
      'features/settings/useSettingsFieldText.ts': SHARED_IMPORT,
    }))).toEqual([])
  })

  it('names the shared pure module imported by a file outside the table', () => {
    expect(boundaryViolations(settingsTree({ 'features/settings/otherModel.ts': SHARED_IMPORT }))).toEqual([
      "B7 features/settings/otherModel.ts: import '@shared/utils/reviewCountChoices'",
    ])
  })

  it('names another shared module imported by a file of the table', () => {
    expect(boundaryViolations(settingsTree({ 'features/settings/cardRolesModel.ts': "import { api } from '@shared/api'\n" }))).toEqual([
      "B7 features/settings/cardRolesModel.ts: import '@shared/api'",
    ])
  })

  const PURE_PATH = 'shared/utils/reviewCountChoices.ts'
  const pureViolations = (source: string) => sharedPureViolations(treeOf({ [PURE_PATH]: source }))

  it('passes a shared pure module with no import and no input or output', () => {
    expect(pureViolations('export const REVIEW_COUNT_HIDDEN: readonly number[] = [-1]\n')).toEqual([])
  })

  it('names a shared pure module that is missing', () => {
    expect(sharedPureViolations(treeOf({}))).toEqual(['B16 @shared/utils/reviewCountChoices: missing'])
  })

  it('names an import of the shared pure module, a dynamic one included', () => {
    expect(pureViolations("import { ref } from 'vue'\nexport const a = 1\n")).toEqual(["B16 @shared/utils/reviewCountChoices: import 'vue'"])
    expect(pureViolations("export const load = () => import('./other')\n")).toContain("B16 @shared/utils/reviewCountChoices: import './other'")
  })

  it.each([
    ['navigator', "export const send = () => navigator.sendBeacon('/log', 'x')\n"],
    ['XMLHttpRequest', 'export const open = () => new XMLHttpRequest()\n'],
    ['WebSocket', "export const open = () => new WebSocket('wss://x')\n"],
    ['EventSource', "export const open = () => new EventSource('/x')\n"],
    ['fetch', "export const get = () => fetch('/x')\n"],
    ['fetch', 'export const get = fetch\n'],
    ['sendBeacon', "export const send = (beacon: Navigator['sendBeacon']) => beacon\n"],
    ['localStorage', "export const read = () => localStorage.getItem('k')\n"],
    ['indexedDB', "export const open = () => indexedDB.open('db')\n"],
    ['window', 'export const w = () => window.location.href\n'],
    ['import(', 'export const load = (name: string) => import(name)\n'],
  ])('names input or output with no import (%s)', (hit, source) => {
    const violations = pureViolations(source)
    expect(violations).toHaveLength(1)
    expect(violations[0]).toMatch(/^B16 @shared\/utils\/reviewCountChoices: uses '/)
    expect(violations[0]).toContain(hit.replace(/\($/, ''))
  })

  it('passes a clean designer with the document feature, and names each document violation', () => {
    const clean = treeOf(cleanDocumentFeatures())
    expect(boundaryViolations(resolve(clean, 'designer/inspector'))).toEqual([])
    expect(documentImportViolations(clean)).toEqual([])
    expect(documentFeatureViolations(resolve(clean, 'document'))).toEqual([])

    const boundary = treeOf(boundaryDocumentFeatures())
    const feature = boundaryViolations(resolve(boundary, 'designer/inspector'))
    expect(feature).toEqual(expect.arrayContaining([
      "B9 features/zeta/ZetaTab.vue: uses 'axios'",
      "B9 features/zeta/register.ts: uses '@shared/api'",
      "B9 features/zeta/messages.ts: uses 'fetch('",
      "B8 features/zeta/useZeta.ts: import '@/features/document/api/qa'",
    ]))
    expect(violationCodes(feature)).toEqual(['B8', 'B9'])
    expect(documentImportViolations(boundary).sort()).toEqual([
      "B10 designer/center/peek.ts: import '../../document/api/review'",
      "B10 designer/center/rootPeek.ts: import '../../document'",
      "B10 designer/inspector/features/zeta/useZeta.ts: import '@/features/document/api/qa'",
    ])
    expect(documentFeatureViolations(resolve(boundary, 'document')).sort()).toEqual([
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

  it('passes an opener that opens the document window, and names any browser tab, the opener included', () => {
    expect(windowOpenViolations(treeOf(cleanOpenInspector()))).toEqual([])
    expect(windowOpenViolations(treeOf(boundaryOpenInspector())).sort()).toEqual([
      'B15 features/omega/useOmega.ts: opens a browser tab',
      'B15 openDocument.ts: does not open the document window',
      'B15 openDocument.ts: opens a browser tab',
      'B15 parts/LinkPart.vue: opens a browser tab',
    ])
  })

  it('fails registrations on key, order, value sets and languages, and not on naming an undecided feature', async () => {
    const violations = await registryViolations(brokenRegistrations())
    expect(violations).toEqual(expect.arrayContaining([
      "B4/B5 features/two: key 'one' differs from the folder name",
      "B4/B5 features/two: key 'one' is already registered by features/one",
      'B4/B5 features/two: order 10 is already used by features/one',
      "B4/B5 features/three: ownerships has unknown value 'legacy'",
      "B4/B5 features/three: docTypes 'WP' is not a type of cardKinds [test]",
      'B12 features/one: ja keys differ from ko',
    ]))
    expect(violationCodes(violations)).toEqual(['B12', 'B4/B5'])
  })

  it('names a registry that misses a folder, holds a key without a folder or miscounts the globbed modules, and passes a registry that matches', () => {
    expect(registryFolderViolations(['one', 'two'], ['one', 'two'], 2)).toEqual([])
    expect(registryFolderViolations(['one', 'two'], ['one', 'three'], 1)).toEqual([
      'B13 features/two: has a register.ts but is not in the registry',
      'B13 three: is in the registry but has no feature folder with a register.ts',
      'B13 the module glob found 1 register.ts files, the folders have 2',
    ])
  })

  it('lists the feature folders of an inspector root and leaves out its files', () => {
    const root = treeOf({ 'features/one/register.ts': '', 'features/two/messages.ts': '', 'features/loose.ts': '' })
    expect(featureFolders(root)).toEqual(['one', 'two'])
    expect(featureFolders(treeOf({ 'other/x.ts': '' }))).toEqual([])
  })

  it('lets a feature call the vue scope functions although their names contain a marker', () => {
    expect(undecidedViolations(treeOf({ 'features/one/useOne.ts': 'export function useOne() {\n  return getCurrentScope() ?? effectScope()\n}\n' }))).toEqual([])
  })

  it('names a call or a template handler for an undecided feature, and not the plain naming of one', () => {
    expect(undecidedViolations(treeOf(undecidedInspector())).sort()).toEqual([
      "B14 features/one/useOne.ts: calls 'delegateSave('",
      "B14 features/tscRunner/TscRunnerTab.vue: handler 'startTsc'",
      "B14 features/tscRunner/useTscRunner.ts: calls 'tscRun('",
    ])
  })
})
