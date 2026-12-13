import { describe, expect, it } from 'vitest'
import { resolve } from 'node:path'
import { pathViolations, splitViolations } from '@testkit/rules/folderRules'
import {
  documentFeatureViolations, documentImportViolations, featureFolders, featureViolations, frameViolations, realRegistrationModules,
  registryHoldsFeatureFolders, registryViolations, sharedPureViolations, undecidedViolations, windowOpenViolations,
} from '@testkit/rules/inspectorRules'
import { realRoots } from '@testkit/rules/sourceFiles'

const { srcRoot } = realRoots
const INSPECTOR = resolve(srcRoot, 'features/designer/inspector')
const FEATURES_ROOT = resolve(srcRoot, 'features')
const FEATURES = featureFolders(INSPECTOR)

// The exact lines of the rules each feature folder breaks today, by rule. A line that is not listed here is a new violation and fails
// the plain check of its folder. A line that is fixed must leave its list; a rule with no line left leaves the folder; a folder with no rule left leaves the table.
const NOT_KIND = '(register / messages / *Model.ts / use*.ts / *.vue)'
const KNOWN_BREAKS: Record<string, Record<string, string[]>> = {
  designCard: { 'B7 imports': ["B7 features/designCard/designCardModel.ts: import '../../../center/graph/instructionVisibility'"] },
  documents: { 'B8 imports': ["B8 features/documents/DocumentsTab.vue: import '@/features/documentWindow'"] },
  gateCard: {
    'B7 imports': ["B7 features/gateCard/gateCardModel.ts: import '../../../center/graph/instructionVisibility'"],
    'B8 imports': ["B8 features/gateCard/GateActions.vue: import '@/components/ui/ConfirmDialog.vue'"],
  },
  merge: { 'B8 imports': ["B8 features/merge/useMerge.ts: import '@shared/aiProvidersChanged'"] },
  researchCard: { 'B7 imports': ["B7 features/researchCard/researchCardModel.ts: import '../../../center/graph/instructionVisibility'"] },
  settings: {
    'B8 files': [`B8 features/settings/settingsTab.css: not a feature file kind ${NOT_KIND}`],
    'B8 imports': [
      "B8 features/settings/useCardSettings.ts: import '@shared/aiProvidersChanged'",
      "B8 features/settings/useCardSettings.ts: import '../../../center/graph/testCardLines'",
      "B8 features/settings/useSettings.ts: import '@shared/aiProvidersChanged'",
      "B8 features/settings/useSettingsFieldText.ts: import '../../parts/durationModel'",
      "B8 features/settings/useSettingsGearWindow.ts: import '@/core/display/fontScale'",
    ],
  },
  taskCard: {
    'B7 imports': ["B7 features/taskCard/taskCardModel.ts: import '../../../center/graph/instructionVisibility'"],
    'B8 imports': [
      "B8 features/taskCard/ReflectionLine.vue: import '@/components/ui/IconButton.vue'",
      "B8 features/taskCard/ReflectionLine.vue: import '@/features/reflectionWindow'",
      "B8 features/taskCard/ReflectionLine.vue: import '../../useInspectorResource'",
    ],
  },
  testSpec: { 'B8 files': [`B8 features/testSpec/testBrief.ts: not a feature file kind ${NOT_KIND}`] },
  verification: {
    'B7 imports': [
      "B7 features/verification/verificationModel.ts: import '@/features/document'",
      "B7 features/verification/verificationModel.ts: import '../../parts/slotStateView'",
    ],
    'B8 imports': ["B8 features/verification/VerificationRow.vue: import '@/components/ui/ConfirmDialog.vue'"],
  },
}
const CLEAN_FEATURES = FEATURES.filter((key) => !(key in KNOWN_BREAKS))
// The frame rules the inspector breaks today, by rule.
const FRAME_BREAKS: Record<string, string[]> = {
  'B1 files': ['documentRefusals.ts', 'inspectorHeader.css', 'useInspectorHeaderPill.ts', 'useInspectorTitleEdit.ts'].map((name) => `B1 ${name}: not an Inspector root entry`),
  'B2 imports': ["B2 InspectorHeader.vue: import '@/features/project/cardIds'", "B2 InspectorHeader.vue: import '../center/graph/cardStateView'", "B2 InspectorHeader.vue: import '../center/canvas/AiUnavailableTip.vue'"],
}
const DOCUMENT_IMPORT_BUG = ["B11 document/api/settings.ts: import '@shared/myCardRunDefaults'"]

// A violation line belongs to a rule code (B1, B2 and so on) and to what it names: an import or text, or a file or folder.
const ruleOf = (line: string): string => `${line.split(' ')[0]} ${/: (?:import|uses) '/.test(line) ? 'imports' : 'files'}`
const ruleLines = (lines: readonly string[], rule: string): string[] => lines.filter((line) => ruleOf(line) === rule)

describe('designer inspector structure rules on the real source', () => {
  it.fails('product bug: the inspector root holds four helper files beyond its entries', () => {
    expect(splitViolations(ruleLines(frameViolations(INSPECTOR), 'B1 files'), FRAME_BREAKS['B1 files']!).known).toEqual([])
  })

  it.fails('product bug: InspectorHeader.vue imports cardIds, cardStateView and AiUnavailableTip beyond the frame contracts', () => {
    expect(splitViolations(ruleLines(frameViolations(INSPECTOR), 'B2 imports'), FRAME_BREAKS['B2 imports']!).known).toEqual([])
  })

  it('keeps the parts folder of the inspector to the part rules, apart from the known lines', () => {
    expect(splitViolations(frameViolations(INSPECTOR), Object.values(FRAME_BREAKS).flat()).rest).toEqual([])
  })

  it.each(CLEAN_FEATURES.length > 0 ? CLEAN_FEATURES : ['(no feature folder yet)'])('keeps the rules of the feature folder %s', (key) => {
    if (CLEAN_FEATURES.length === 0) {
      expect(CLEAN_FEATURES).toEqual([])
      return
    }
    expect(featureViolations(INSPECTOR, key)).toEqual([])
  })

  for (const [key, breaks] of Object.entries(KNOWN_BREAKS)) {
    for (const [rule, lines] of Object.entries(breaks)) {
      it.fails(`product bug: the feature folder ${key} breaks rule ${rule}`, () => {
        expect(splitViolations(ruleLines(featureViolations(INSPECTOR, key), rule), lines).known).toEqual([])
      })
    }

    const userNamesBreaks = key === 'testSpec' ? [
      "B8 features/testSpec/windows/CaseWindow.vue: import './userNames'",
      "B8 features/testSpec/windows/userNames.ts: not a test card window file",
    ] : []
    for (const line of userNamesBreaks) {
      it.fails(`product bug: recorded user names breaks inspector structure: ${line}`, () => {
        expect(splitViolations(featureViolations(INSPECTOR, key), [line]).known).toEqual([])
      })
    }

    it(`keeps the other rules and lines of the feature folder ${key}`, () => {
      expect(splitViolations(featureViolations(INSPECTOR, key), [...Object.values(breaks).flat(), ...userNamesBreaks]).rest).toEqual([])
    })
  }

  it('keeps the registrations to the registry contract and the same message keys in the three languages', async () => {
    expect(await registryViolations(realRegistrationModules())).toEqual([])
  })

  it('lets a feature name an undecided operation, but not call it or wire a handler named after it', () => {
    expect(undecidedViolations(INSPECTOR)).toEqual([])
  })

  it('lets the designer import the document feature only through its index', () => {
    expect(documentImportViolations(FEATURES_ROOT)).toEqual([])
  })

  it.fails('product bug: the document feature imports shared/myCardRunDefaults, which is not the shared transport', () => {
    expect(splitViolations(documentFeatureViolations(resolve(FEATURES_ROOT, 'document')), DOCUMENT_IMPORT_BUG).known).toEqual([])
  })

  it('lets the document feature import the shared transport and its own files only, hold no screen and export through its index only', () => {
    expect(splitViolations(documentFeatureViolations(resolve(FEATURES_ROOT, 'document')), DOCUMENT_IMPORT_BUG).rest).toEqual([])
  })

  it('keeps the shared modules the inspector imports by exact edge pure: no import, no input or output', () => {
    expect(sharedPureViolations(srcRoot)).toEqual([])
  })

  it('opens no browser tab from the inspector; the document opener opens the in-tab document window', () => {
    expect(windowOpenViolations(INSPECTOR)).toEqual([])
    expect(pathViolations(srcRoot, { present: ['features/designer/inspector/openDocument.ts'] })).toEqual([])
  })

  it('holds in the module registry exactly the feature folders that have a registration file', async () => {
    expect(await registryHoldsFeatureFolders(INSPECTOR)).toEqual([])
  })
})
