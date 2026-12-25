import { describe, expect, it } from 'vitest'
import { FORBIDDEN, importBugLines, importViolations, listDifference, NOT_ALLOWED, readFiles, readFolder, splitViolations, textViolations } from '@testkit/rules/folderRules'
import {
  baseStyleViolations, centerImportViolations, longerThan, PURE_CENTER_PATH, pureLogicImportViolations, statementViolations,
  typeOnlyImportViolations, vueFlowPinViolations,
} from '@testkit/rules/designerRules'
import { realRoots } from '@testkit/rules/sourceFiles'

const { srcRoot } = realRoots
const CENTER = 'features/designer/center'
const centerFiles = () => readFolder(srcRoot, CENTER, { extensions: /./ })

const CENTER_FILES = [
  'DesignerCenter.vue',
  'SubflowCardDialog.vue',
  'canvas/dropTarget.ts',
  'centerSubflowEdit.ts',
  'edit/innerConnections.ts',
  'edit/subflowSteps.ts',
  'graph/flowOutline.ts',
  'FlowTabStrip.vue',
  'canvas/FlowCanvas.vue',
  'canvas/FlowEdgePath.vue',
  'canvas/FlowNodeCard.vue',
  'canvas/edgeGeometry.ts',
  'canvas/vueFlowMapping.ts',
  'canvasView.ts',
  'designerCenterSession.ts',
  'flowTabs.ts',
  'graph/edgeProgress.ts',
  'graph/cardStateView.ts',
  'graph/nodeTitle.ts',
  'graph/orphanDocument.ts',
  'graph/fixtureFlowGraphSource.ts',
  'graph/flowGraph.ts',
  'graph/flowGraphSource.ts',
  'graph/serverFlowGraphSource.ts',
  'layoutSaveQueue.ts',
  'edit/cardRemoval.ts',
  'edit/connectionRules.ts',
  'edit/draftController.ts',
  'edit/draftEditor.ts',
  'edit/draftModel.ts',
  'edit/graphEditCommands.ts',
  'run/flowRunControl.ts',
  'edit/editHistory.ts',
  'edit/draftActions.ts',
  'arrange/arrangeNodes.ts',
  'arrange/autoLayout.ts',
  'arrange/directionalLayout.ts',
  'arrange/edgeCurve.ts',
  'arrange/layoutBands.ts',
  'arrange/layoutInput.ts',
  'arrange/layoutLanes.ts',
  'canvas/canvasMenuContract.ts',
  'canvas/cardDocumentButtons.ts',
  'canvas/edgeRouting.ts',
  'canvas/flowCanvas.css',
  'canvas/flowNodeCard.css',
  'canvas/gateHeaderState.ts',
  'centerArchive.ts',
  'centerCanvases.ts',
  'centerCardMenu.ts',
  'centerGraphRead.ts',
  'centerLayout.ts',
  'centerPairedSignals.ts',
  'centerRunStatus.ts',
  'centerSessionTypes.ts',
  'centerTitles.ts',
  'edit/pendingDraft.ts',
  'flowTabCompact.ts',
  'flowTabConflicts.ts',
  'flowTabMarks.ts',
  'flowTabStripMarks.css',
  'flowTabStripTabs.css',
  'gitTabActivity.ts',
  'graph/cardIds.ts',
  'graph/commandCardView.ts',
  'graph/instructionVisibility.ts',
  'graph/revisionView.ts',
  'graph/subflow.ts',
  'graph/testCardLines.ts',
  'run/GraphTimeMachineDialog.vue',
  'run/completedCommandAck.ts',
  'run/flowCardMenu.ts',
  'run/flowRunControlTypes.ts',
  'run/flowRunLock.ts',
  'run/runCommandLock.ts',
  'run/runCommandStore.ts',
  'run/runFailureDiagnostic.ts',
  'run/v01RunControl.ts',
  'useFlowTabDrag.ts',
  'useFlowTabMarks.ts',
  'useFlowTabOverflow.ts',
]

// The model, rules and session of the center: the files that no screen and no vue flow may reach.
const PURE_FILES = [
  'graph/cardStateView.ts', 'graph/commandCardView.ts', 'graph/edgeProgress.ts', 'graph/fixtureFlowGraphSource.ts',
  'graph/flowGraph.ts', 'graph/flowGraphSource.ts', 'graph/flowOutline.ts', 'graph/instructionVisibility.ts', 'graph/nodeTitle.ts', 'graph/orphanDocument.ts', 'graph/revisionView.ts',
  'graph/serverFlowGraphSource.ts', 'graph/subflow.ts', 'graph/testCardLines.ts', 'flowTabs.ts', 'canvasView.ts', 'designerCenterSession.ts', 'layoutSaveQueue.ts',
]

// Files added for the server graph and the edit commands, kept small.
const GRAPH_FILES = [
  'features/project/flowCanvasApi.ts', 'features/project/flowCanvasEvents.ts', 'features/designer/center/graph/serverFlowGraphSource.ts',
  'features/designer/center/layoutSaveQueue.ts', 'features/project/flowGraphApi.ts', 'features/designer/center/edit/connectionRules.ts',
  'features/designer/center/edit/draftController.ts', 'features/designer/center/edit/draftEditor.ts', 'features/designer/center/edit/draftModel.ts',
  'features/designer/center/edit/graphEditCommands.ts',
]
const EDIT_LOGIC = GRAPH_FILES.filter((path) => /center\/edit\/[a-zA-Z]+\.ts$/.test(path))

// The exact lines of each known bug. A line that is not listed here is a new violation: it stays in the rest of its judgment,
// and the plain check of that judgment must hold it to an empty list.
const EXTRA_FILE_BUG = [
  'canvas/AiUnavailableTip.vue', 'canvas/FlowLineBand.vue', 'canvas/lineBands.ts', 'centerCardEdit.ts', 'run/CardDiscardDialog.vue', 'run/MultiCardSettingsDialog.vue',
].map((path) => `unexpected: ${path}`)
const MOVED_FILE_BUG = ['missing: graph/cardIds.ts']
const IMPORT_BEYOND_LIST_BUG = importBugLines({
  'DesignerCenter.vue': ['@/features/conversation/flowChatActivity', '@/core/display/fontScale'],
  'canvas/AiUnavailableTip.vue': ['@/components/ui/FloatingTip.vue'],
  'canvas/FlowNodeCard.vue': [
    '@/components/ui/ConfirmDialog.vue', '../../cardDefaultTitle', '../../inspector/features/commandCard/useCommandCardWindows', '@/features/documentWindow/documentWindowModel',
  ],
  'canvas/vueFlowMapping.ts': ['../../inspector/features/gateCard/useGateApproval', '../../inspector/features/commandCard/useCommandCard'],
  'centerCardEdit.ts': ['@/features/document'],
  'centerSessionTypes.ts': ['./run/v01RunControl'],
  'designerCenterSession.ts': ['./run/v01RunControl'],
  'edit/pendingDraft.ts': ['@/core/auth/currentUser'],
  'flowTabConflicts.ts': ['@/features/project/projectEvents'],
  'graph/commandCardView.ts': ['@/features/project/types'],
  'graph/flowGraphSource.ts': ['@/features/project/flowRunApi'],
  'graph/serverFlowGraphSource.ts': ['@/features/project/flowRunApi'],
  'run/MultiCardSettingsDialog.vue': ['@/features/document'],
  'run/flowRunControl.ts': ['@/core/auth/currentUser', '@/features/project/flowRunApi', '@shared/utils/uuid'],
  'run/flowRunControlTypes.ts': ['@/features/project/flowRunApi'],
  'run/runCommandLock.ts': ['../../../../shared/utils/uuid.ts'],
  'run/runCommandStore.ts': ['../../../../shared/utils/uuid.ts'],
}, NOT_ALLOWED)
const IMPORT_LEAVES_BUG = importBugLines({
  'DesignerCenter.vue': ['../flowTerminal/state', '../inspector/features/gateCard/gateHeaderModel'],
  'FlowTabStrip.vue': ['../flowTerminal/words'],
  'centerCardEdit.ts': ['../inspector/features/settings/cardSettingsModel'],
  'centerCardMenu.ts': ['../inspector/features/gateCard/useGateApproval', '../inspector/inspectorTarget'],
  'flowTabMarks.ts': ['../top/designerTop'],
}, 'leaves the center folder')
const SHARED_IMPORT_BUG = importBugLines({ 'run/flowRunControl.ts': ['@shared/utils/uuid'] }, FORBIDDEN)
const STORAGE_BUG = [
  "edit/pendingDraft.ts: owner of state ('localStorage')", "flowTabCompact.ts: owner of state ('localStorage')", "flowTabMarks.ts: owner of state ('localStorage')",
  "run/flowRunControl.ts: owner of state ('localStorage')", "run/runCommandLock.ts: owner of state ('localStorage')", "run/runCommandStore.ts: owner of state ('localStorage')",
  "run/runFailureDiagnostic.ts: owner of state ('sessionStorage')",
]
// The four graph files that run past 300 lines; the pattern names the files and leaves the line counts free, as the files grow.
const LONG_FILE_BUG = /^(features\/project\/flowCanvasApi\.ts|features\/designer\/center\/graph\/serverFlowGraphSource\.ts|features\/designer\/center\/edit\/draftController\.ts|features\/designer\/center\/edit\/draftEditor\.ts): \d+ lines, the limit is 300$/
const PENDING_VALUE_BUG = ["features/designer/center/layoutSaveQueue.ts: import { readPending, writePending } from './edit/pendingDraft'"]

describe('designer center boundaries', () => {
  const fileLines = () => listDifference(centerFiles().map((file) => file.path), CENTER_FILES)
  const importLines = () => centerImportViolations(centerFiles())
  const storageLines = () => textViolations(centerFiles(), [{ pattern: /localStorage|sessionStorage/, reason: 'owner of state' }])

  it.fails('product bug: the center holds six files beyond its list (line bands, card edit, discard dialog and more)', () => {
    expect(splitViolations(fileLines(), EXTRA_FILE_BUG).known).toEqual([])
  })

  it.fails('product bug: the center list names graph/cardIds.ts that moved out', () => {
    expect(splitViolations(fileLines(), MOVED_FILE_BUG).known).toEqual([])
  })

  it('holds every file of the center list and no other file beyond the six known ones', () => {
    expect(splitViolations(fileLines(), [...EXTRA_FILE_BUG, ...MOVED_FILE_BUG]).rest).toEqual([])
  })

  it('imports vue flow only inside the canvas folder, anywhere in src', () => {
    expect(importViolations(readFolder(srcRoot, ''), {
      forbidden: /^@vue-flow\//,
      except: (path, _specifier) => path.startsWith(`${CENTER}/canvas/`),
    })).toEqual([])
  })

  it('keeps the model, rules and session free of screens and vue flow', () => {
    const pure = centerFiles().filter((file) => PURE_CENTER_PATH.test(file.path))
    expect(listDifference(pure.map((file) => file.path), PURE_FILES)).toEqual([])
    expect(importViolations(pure, { forbidden: /\.vue$|^@vue-flow\// })).toEqual([])
  })

  it.fails('product bug: center files import conversation, fontScale, flowTerminal, inspector, document and project api modules beyond the allowed list', () => {
    expect(splitViolations(importLines(), IMPORT_BEYOND_LIST_BUG).known).toEqual([])
  })

  it.fails('product bug: center files reach flowTerminal, inspector and top band files outside their own folder', () => {
    expect(splitViolations(importLines(), IMPORT_LEAVES_BUG).known).toEqual([])
  })

  it('imports nothing beyond the allowed list and nothing outside its own folder, apart from the known imports', () => {
    expect(splitViolations(importLines(), [...IMPORT_BEYOND_LIST_BUG, ...IMPORT_LEAVES_BUG]).rest).toEqual([])
  })

  it.fails('product bug: run/flowRunControl.ts imports shared/utils/uuid', () => {
    expect(splitViolations(importViolations(centerFiles(), { forbidden: /^@shared\// }), SHARED_IMPORT_BUG).known).toEqual([])
  })

  it('imports nothing from the shared modules, apart from the known import', () => {
    expect(splitViolations(importViolations(centerFiles(), { forbidden: /^@shared\// }), SHARED_IMPORT_BUG).rest).toEqual([])
  })

  it('never reaches explorers, the shell, designer shared files or the designer index and imports no store, request library or router', () => {
    expect(importViolations(centerFiles(), {
      forbidden: /projectExplorer|fileExplorer|\/shell\/|designer\/shared|^\.\.\/index$|@\/features\/designer|^pinia$|^axios$|^vue-router$/,
    })).toEqual([])
  })

  it.fails('product bug: seven center files keep drafts, tab marks and run state in local or session storage', () => {
    expect(splitViolations(storageLines(), STORAGE_BUG).known).toEqual([])
  })

  it('keeps drafts, tab marks and run state out of local and session storage in every other center file', () => {
    expect(splitViolations(storageLines(), STORAGE_BUG).rest).toEqual([])
  })

  it('defines no store in the center', () => {
    expect(textViolations(centerFiles(), [{ pattern: /defineStore/, reason: 'owner of state' }])).toEqual([])
  })

  it('never loads the vue flow default theme, and only the canvas screen loads the base style', () => {
    expect(textViolations(readFolder(srcRoot, ''), [{ pattern: /theme-default\.css/, reason: 'default theme' }])).toEqual([])
    expect(baseStyleViolations(centerFiles(), ['canvas/FlowCanvas.vue'])).toEqual([])
  })

  it('pins the vue flow package to one version and adds no other vue flow package', () => {
    expect(vueFlowPinViolations(srcRoot, '1.48.2')).toEqual([])
  })
})

describe('designer center graph files', () => {
  const longLines = () => longerThan(readFiles(srcRoot, GRAPH_FILES), 300)
  const layoutQueueLines = () => statementViolations(readFiles(srcRoot, [GRAPH_FILES[3]!])[0]!, /^import type .* from '\.\/graph\/flowGraph(Source)?'$/)

  it.fails('product bug: four graph files run past 300 lines', () => {
    expect(splitViolations(longLines(), LONG_FILE_BUG).known).toEqual([])
  })

  it('keeps every other graph file at 300 lines or fewer', () => {
    expect(splitViolations(longLines(), LONG_FILE_BUG).rest).toEqual([])
  })

  it('lets the server graph source take only types from the project part and own no transport', () => {
    expect(typeOnlyImportViolations(readFiles(srcRoot, [GRAPH_FILES[2]!])[0]!)).toEqual([])
  })

  it('keeps the edit commands, pre-check, draft editor and controller free of vue, vue flow and transport', () => {
    expect(EDIT_LOGIC).toHaveLength(5)
    for (const file of readFiles(srcRoot, EDIT_LOGIC)) expect(pureLogicImportViolations(file), file.path).toEqual([])
  })

  it('keeps the graph saver transport inside the project part and its public surface type-only', () => {
    expect(textViolations(readFiles(srcRoot, ['features/project/index.ts']), [{ pattern: /export \{[^}]*flowGraphApi|from '\.\/flowGraphApi'/, reason: 'transport on the public surface' }])).toEqual([])
    expect(statementViolations(readFiles(srcRoot, ['features/project/flowGraphApi.ts'])[0]!, /'@shared\/api'|'\.\/flowCanvasApi'|'\.\/types'/)).toEqual([])
  })

  it.fails('product bug: layoutSaveQueue.ts imports values from edit/pendingDraft, not only types', () => {
    expect(splitViolations(layoutQueueLines(), PENDING_VALUE_BUG).known).toEqual([])
  })

  it('imports only types from the graph model and its source in layoutSaveQueue.ts, apart from the known value import', () => {
    expect(splitViolations(layoutQueueLines(), PENDING_VALUE_BUG).rest).toEqual([])
  })
})
