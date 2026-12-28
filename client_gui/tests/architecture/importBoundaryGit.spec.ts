import { describe, expect, it } from 'vitest'
import { quotedList } from '@testkit/rules/dictionaryRules'
import {
  consumerViolations, filesUnder, importBugLines, importViolations, listDifference, NOT_ALLOWED, readFiles, readFolder, readSource, splitViolations,
} from '@testkit/rules/folderRules'
import { realRoots } from '@testkit/rules/sourceFiles'

const { srcRoot } = realRoots
const FOLDER = 'features/git'
const everyFile = () => readFolder(srcRoot, FOLDER, { extensions: /./ })

const PART_FILES = [
  'DesignerGitPanel.vue', 'GitAiResolvingCard.vue', 'GitApplyAccordion.vue', 'GitApplyInfo.vue', 'GitMergeResultPush.vue',
  'GitCenterDiffView.vue', 'GitChangeFolder.vue', 'GitChangeRow.vue', 'GitChangeSection.vue', 'GitChangesAccordion.vue',
  'GitCommitBar.vue', 'GitWorktreePanel.vue', 'GitQuickActions.vue', 'gitExecution.ts',
  // The git modeless window and its status tab.
  'GitWorktreeStatus.vue', 'GitWorktreeWindow.vue', 'GitConflictCard.vue', 'GitConflictWindow.vue', 'GitConnectWindow.vue',
  // The requests of the connection window, and the button that opens it outside the panel.
  'gitConnect.ts', 'GitSettingsButton.vue',
  'GitStation.vue', 'GitStationWindow.vue', 'GitStationGraph.vue', 'GitStationDetail.vue', 'GitStationBranches.vue', 'GitStationActions.vue', 'GitStationPhone.vue', 'stationBranches.ts', 'stationGraph.ts', 'stationWire.ts', 'GitStatusErrorCard.vue', 'GitUnlinkedCard.vue', 'GitDirtyCard.vue', 'GitExceptionList.vue',
  'GitFileRow.vue', 'GitHeader.vue', 'GitHoldCard.vue', 'GitIcon.vue', 'GitPushErrorWindow.vue', 'GitPushFailureCard.vue',
  'GitReviewCard.vue',
  // The re-approval block and the direct resolver's chunk split.
  'GitReapproveBlock.vue', 'conflictChunks.ts',
  // The shared merge abort confirm and the administrator's list of failed cleanups.
  'GitAbortFailures.vue', 'abortMerge.ts', 'api.ts', 'gitCenterDiff.ts', 'gitPanel.css',
  // The rest of the panel stylesheet, imported after the first one by the panel.
  'gitPanelConnect.css', 'gitPanelWorktree.css', 'gitPanelApply.css', 'gitPanelDiff.css',
  // Modules split out of the session, worktree and api files when they grew past 800 lines.
  'apiWire.ts', 'gitSessionActions.ts', 'gitSessionModel.ts', 'gitSessionViews.ts', 'gitWorktreeModel.ts', 'worktreeExecution.ts',
  'worktreeFileActions.ts', 'worktreeReads.ts', 'worktreeScreen.ts', 'worktreeViews.ts', 'worktreeWire.ts', 'worktreeWorkBase.ts',
  'gitSession.ts', 'gateOperations.ts', 'gitSource.ts', 'gitWorktreeSession.ts', 'index.ts', 'types.ts', 'worktreeList.ts', 'worktreeReasons.ts',
]

const ALLOWED_IMPORTS = [
  /^vue$/,
  /^vue-i18n$/,
  // The gate parts shared with the designer inspector.
  /^@\/features\/gate\/(GateSettingsSummary\.vue|useGateRecoveryRefresh)$/,
  /^\.\/[A-Za-z]+(\.vue|\.css)?$/,
  /^\.\.\/\.\.\/components\/ui\/[A-Za-z]+\.vue$/,
  /^@\/features\/project$/,
  // The gate operation adapter uses the document wire API and the shared event subscription.
  /^@\/features\/document$/,
  /^@\/features\/project\/useInspectorResource$/,
  // The center diff reuses the conversation's pure line diff.
  /^@\/features\/conversation$/,
  // Who the person is (administrator or not), for the forced cleanup only they may see.
  /^@\/core\/auth\/currentUser$/,
  // Whether the Designer is the shown tab of the workspace (its document listeners).
  /^@\/core\/overlay\/panes$/,
  /^@shared\/api$/,
  /^@shared\/gitErrors$/,
  // The server's capabilities (read-only turns on a refused git write).
  /^@shared\/permissions\/capabilities$/,
  // The server's refusal of a merge as one sentence, shown where a merge or conflict control is off.
  /^@shared\/permissions\/denial$/,
  /^@shared\/utils\/uuid$/,
]

const SCREEN_FREE = ['types.ts', 'api.ts', 'gitSource.ts', 'gitSession.ts', 'gitWorktreeSession.ts', 'gitCenterDiff.ts', 'worktreeList.ts', 'worktreeReasons.ts']
const BASE_APPLY_PARTS = ['GitApplyAccordion.vue', 'GitApplyInfo.vue', 'GitMergeResultPush.vue']
const WORKTREE_AREA = /worktree|Worktree|GitChange|GitCommitBar|CenterDiff|GitApply|GitMergeResult/

// The exact lines of each known bug. A line that is not listed here is a new violation and fails the plain check of its judgment.
const IMPORT_BUG = importBugLines({
  'GitAbortFailures.vue': ['@/core/device'],
  'GitCenterDiffView.vue': ['@/core/display/fontScale'],
  'GitChangeFolder.vue': ['@/core/device'],
  'GitChangeRow.vue': ['@/core/device'],
  'GitConflictCard.vue': ['@/core/device', '@/core/display/fontScale'],
  'GitDirtyCard.vue': ['@/core/device'],
  'GitExceptionList.vue': ['@/core/device'],
  'GitHoldCard.vue': ['@/core/device'],
  'GitPushFailureCard.vue': ['@/core/device'],
  'GitReapproveBlock.vue': ['@/core/device'],
  'GitReviewCard.vue': ['@/core/device'],
  'gitSession.ts': ['@shared/aiProvidersChanged'],
  'gitWorktreeSession.ts': ['@shared/aiProvidersChanged'],
}, NOT_ALLOWED)
const AUTH_WORD_BUG = ["GitQuickActions.vue: uses ''auth''", "gitExecution.ts: uses ''auth''"]
const importLines = () => importViolations(everyFile(), { allowed: ALLOWED_IMPORTS })
const authWordLines = () => importViolations(everyFile(), { body: /'auth'/ })

describe('git part boundaries', () => {
  it.fails('product bug: mergeNeed.ts is in the git part but not in its file list', () => {
    expect(splitViolations(listDifference(filesUnder(srcRoot, FOLDER), PART_FILES), /^unexpected: mergeNeed\.ts$/).known).toEqual([])
  })

  it('holds every file of the git part list and no other file', () => {
    expect(splitViolations(listDifference(filesUnder(srcRoot, FOLDER), PART_FILES), /^unexpected: mergeNeed\.ts$/).rest).toEqual([])
  })

  it('keeps the flow tab copy of the merge review states equal to the panel list', () => {
    const tab = quotedList(readSource(srcRoot, 'features/designer/center/flowTabConflicts.ts'), 'TAB_REVIEW_STATES')
    expect(tab.length).toBeGreaterThan(0)
    expect(tab).toEqual(quotedList(readSource(srcRoot, 'features/git/gitSessionModel.ts'), 'REVIEW_STATES'))
  })

  it('reaches the server only through the api file for actions and the project feature for reads', () => {
    const files = everyFile()
    expect(importViolations(files, { forbidden: /^pinia$|^vue-router$|^axios$/, confined: [{ pattern: /^@shared\/api$/, only: ['api.ts'] }] })).toEqual([])
    // Runtime use of the project store loaders belongs to the http source alone; every other file imports types.
    const runtimeUsers = files.filter((file) => /^\s*import\s+\{[^}]*\}\s+from\s+'@\/features\/project'/m.test(file.text)).map((file) => file.path)
    expect(listDifference(runtimeUsers, ['gitSource.ts'])).toEqual([])
  })

  it.fails('product bug: git files import core/device, core/display/fontScale and shared/aiProvidersChanged beyond the allowed list', () => {
    expect(splitViolations(importLines(), IMPORT_BUG).known).toEqual([])
  })

  it('imports only the allowed modules in the git part, apart from the known imports', () => {
    expect(splitViolations(importLines(), IMPORT_BUG).rest).toEqual([])
  })

  it('does not touch the earlier git screens or their store', () => {
    expect(importViolations(everyFile(), { body: /client\/src\/main|useExplorerStore|GitStatusPanel\.vue|GitMergeReviewDialog\.vue|fg:git_/ })).toEqual([])
  })

  it('keeps the model, source and session free of screens', () => {
    expect(importViolations(readFiles(srcRoot, SCREEN_FREE.map((name) => `${FOLDER}/${name}`)), { forbidden: /\.vue$/ })).toEqual([])
  })

  it('never sends the project default action or an omitted action to finalize', () => {
    const files = everyFile()
    expect(importViolations(files.filter((file) => file.path === 'api.ts'), { body: /default_action/ })).toEqual([])
    expect(importViolations(files, { body: /defaultAction|default_finalize_action/ })).toEqual([])
  })

  it.fails('product bug: GitQuickActions.vue and gitExecution.ts carry the quoted word auth that the rule reads as a push failure class', () => {
    expect(splitViolations(authWordLines(), AUTH_WORD_BUG).known).toEqual([])
  })

  it('carries the quoted word auth in no other git file', () => {
    expect(splitViolations(authWordLines(), AUTH_WORD_BUG).rest).toEqual([])
  })

  it('classifies no push failure by non_ff, permission, protected, a failure kind or a diagnostic', () => {
    expect(importViolations(everyFile(), { body: /non_ff|push_failure_kind|'(permission|protected)'|diagnostic:/ })).toEqual([])
  })

  it('is assembled into the designer by the right tool panel only, through the public surface', () => {
    expect(consumerViolations(srcRoot, {
      folder: 'features/designer',
      mention: /features\/git/,
      users: ['features/designer/shell/DesignerRightDock.vue'],
      imports: { 'features/designer/shell/DesignerRightDock.vue': ['@/features/git'] },
    })).toEqual([])
  })

  it('carries no mock-up demo data, fixed branch name or fake success text in the worktree area', () => {
    const files = everyFile().filter((file) => WORKTREE_AREA.test(file.path))
    expect(listDifference(files.map((file) => file.path).filter((path) => BASE_APPLY_PARTS.includes(path)), BASE_APPLY_PARTS)).toEqual([])
    expect(importViolations(files, {
      body: /['"`]v0\.2['"`]|['"`]main['"`]|>\s*(v0\.2|main)\s*<|folderDefs|sampleNames|pendingCommits|mergedCommits|pushedCommits|\(시안\)|mockSwitch|gateText/,
    })).toEqual([])
  })

  it('adds no approval, commit action or push, fetch and finalize call to the base apply parts', () => {
    const parts = everyFile().filter((file) => BASE_APPLY_PARTS.includes(file.path))
    expect(importViolations(parts, { body: /approve|승인 요청|wt\.commit\b|commitSnapshot|finalize|pushBranch|GitApplyRequest|retryApply|applyNow/ })).toEqual([])
    const session = everyFile().filter((file) => file.path === 'gitWorktreeSession.ts')
    expect(importViolations(session, { body: /\bfinalize\(|pushBranch|src\(\)\.push\(|GitApplyRequest/ })).toEqual([])
  })
})
