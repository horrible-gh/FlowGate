import { describe, expect, it } from 'vitest'
import {
  FORBIDDEN, importBugLines, importViolations, listDifference, directFiles, NOT_ALLOWED, readFiles, readFolder, readSource, splitViolations, textViolations,
} from '@testkit/rules/folderRules'
import { importSpecifiers, moduleSpecifiers, importRefs } from '@testkit/rules/importScan'
import { SHARED_PURE_IMPORTS } from '@testkit/rules/inspectorRules'
import { realRoots } from '@testkit/rules/sourceFiles'
import { ruleBodyOf, ruleViolations } from '@testkit/rules/styleRules'

const { srcRoot } = realRoots
const DESIGNER = 'features/designer'
const SHELL = `${DESIGNER}/shell`
const designerFiles = () => readFolder(srcRoot, DESIGNER)
const shellFiles = () => readFolder(srcRoot, SHELL, { recursive: false, extensions: /./ })

const SHELL_FILES = [
  'DesignerBody.vue', 'DesignerBottomDock.vue', 'DesignerCenterColumn.vue', 'DesignerLeftDock.vue', 'DesignerResizeHandle.vue',
  'DesignerRightDock.vue', 'DesignerShell.vue', 'DesignerTop.vue', 'DesignerWorkspace.vue', 'ExplorerModeTabs.vue',
  'ShellPlaceholder.vue', 'designerLayout.ts', 'runFailureToast.ts',
]

const SHELL_IMPORTS = [
  /^vue$/,
  /^vue-i18n$/,
  /^@\/features\/project$/,
  /^\.\.\/\.\.\/\.\.\/components\/ui\/[A-Za-z]+\.vue$/,
  /^\.\/[A-Za-z]+(\.vue)?$/,
  /^@\/features\/project\/explorer\/ProjectExplorer\.vue$/,
  /^@\/features\/project\/explorer\/projectExplorerTree$/,
  // Parts that live outside the designer: flow attachments and notifications.
  /^@\/features\/flowAttachments\/[A-Za-z]+(\.vue)?$/,
  /^@\/features\/notifications\/[A-Za-z]+(\.vue)?$/,
  /^@\/features\/files$/,
  // The center: its screen and session only, and the server graph source the shell hands to the session.
  /^\.\.\/center\/DesignerCenter\.vue$/,
  /^\.\.\/center\/designerCenterSession$/,
  /^\.\.\/center\/graph\/serverFlowGraphSource$/,
  /^\.\.\/inspector\/DesignerInspector\.vue$/,
  // The kind switch offered from the chat.
  /^\.\.\/inspector\/features\/kindSwitch\/useChatKindChoice$/,
  /^\.\.\/center\/graph\/flowGraph$/,
  /^\.\.\/minimap\/DesignerMiniMap\.vue$/,
  /^\.\.\/center\/canvasView$/,
  /^\.\.\/palette\/PalettePanel\.vue$/,
  // A palette drag dropped on the canvas is read through the catalog.
  /^@\/features\/palette\/paletteCatalog$/,
  /^@\/features\/conversation$/,
  /^@\/features\/git$/,
  // The document read handed to the graph source, so auto-layout can follow a sequence root's supersede chain.
  /^@\/features\/document$/,
  /^\.\.\/top\/Designer(Header|MenuBar|Toolbar)\.vue$/,
  /^\.\.\/top\/designerTop$/,
  /^\.\.\/fileMenu\/Designer[A-Za-z]+Dialog\.vue$/,
  /^\.\.\/contextMenu\/DesignerContextMenu\.vue$/,
  /^\.\.\/contextMenu\/attach\/designerMenuConnector$/,
  // The shared single-axis drag interaction of the dock resize handles.
  /^\.\.\/\.\.\/\.\.\/core\/interaction\/axisResize$/,
]

// Only these files of the shell may reach these modules.
const shellExceptions = (path: string, specifier: string): boolean =>
  (path === 'DesignerShell.vue' && specifier === '@/features/ai')
  || (path === 'runFailureToast.ts' && /^\.\.\/center\/run\/(flowRunControl|runFailureDiagnostic)$/.test(specifier))

// Parts of other features that any designer file may import, and the modules the public surfaces are matched against.
const outsideParts = /^@\/features\/((palette|qna|gate|notifications|flowAttachments)\/|project\/(cardIds|useInspectorResource|explorer\/))/
const inOutsideParts = (_path: string, specifier: string): boolean => outsideParts.test(specifier)
// Only a file under inspector/ may match a table key: a path outside it (a Designer file of the same relative name) is never excepted.
const sharedPureEdge = (path: string, specifier: string): boolean =>
  path.startsWith('inspector/') && (SHARED_PURE_IMPORTS[path.slice('inspector/'.length)]?.includes(specifier) ?? false)
const sharedExcept = (path: string, specifier: string): boolean => inOutsideParts(path, specifier) || sharedPureEdge(path, specifier)
const FEATURE_SUBMODULES = /^@\/features\/(?!(project|conversation|git|document|documentWindow|files)$)|features\/project\/(api|store|types)/

// The exact lines of each known bug. A line that is not listed here is a new violation: it stays in the rest of its judgment,
// and the plain check of that judgment must hold it to an empty list.
const SHELL_FILE_BUG = [
  'DesignerTaskbar.vue', 'rightDockTools.ts', 'taskbarIcons.ts', 'useDesignerFileMenu.ts', 'useDesignerRestore.ts', 'useDesignerTopBand.ts', 'useDockSizes.ts',
  'useFlowArchive.ts', 'useRunResults.ts', 'useShellCenter.ts', 'useShellToasts.ts', 'useTargetProject.ts',
].map((name) => `unexpected: ${name}`)
const SHELL_IMPORT_BUG = importBugLines({
  'DesignerBody.vue': ['@/core/display/fontScale'],
  'DesignerBottomDock.vue': ['@/core/display/fontScale'],
  'DesignerCenterColumn.vue': [
    '../inspector/inspectorTarget', '../inspector/features/merge/mergeWindows', '../inspector/features/merge/useMergeAutoOpen',
    '../inspector/features/verification/verificationModel', '../inspector/openDocument', '../inspector/features/testSpec/testCardSession',
    '../center/graph/testCardLines', '../center/canvas/cardDocumentButtons', '@/core/display/fontScale',
  ],
  'DesignerLeftDock.vue': ['@/core/display/fontScale'],
  'DesignerResizeHandle.vue': ['@/core/display/fontScale'],
  'DesignerRightDock.vue': [
    '@/features/attachmentRequests/AttachmentRequestBulkBar.vue', '@/features/attachmentRequests/AttachmentRequestItem.vue', '@/features/project/cardIds',
    '@/features/evidenceDeleteRequests/EvidenceDeleteRequestBulkBar.vue', '@/features/evidenceDeleteRequests/EvidenceDeleteRequestItem.vue',
    '../center/gitTabActivity', '../center/flowTabConflicts', '@/core/display/fontScale',
  ],
  'DesignerShell.vue': [
    '@/components/ui/PermissionNote.vue', '@shared/permissions/capabilities', '@shared/permissions/denial', '../center/run/completedCommandAck',
    '@/core/interaction/clipboard', '../fileMenu/FlowBaseBranchDialog.vue', '../flowTerminal/FlowTerminalHost.vue',
    '@/features/settings/preferences/PreferencesWindow.vue', '@/features/settings/preferences/preferencesWindow', '@/features/settings/preferences/fontScaleSettings',
    '@/features/settings/preferences/designerViewSettings', '@/features/settings/preferences/rightDockSettings', '@/core/display/fontScale',
  ],
  'DesignerTaskbar.vue': [
    '@shared/api', '@shared/aiFinishedCardRetention', '@/core/auth/currentUser', '@/features/ai', '@/features/settings/windows/MeThemeWindow.vue',
    '@/features/settings/windows/MeAgentsWindow.vue', '@/features/settings/windows/MeAccountWindow.vue', '@/features/settings/windows/MeSecurityWindow.vue',
    '@/core/overlay/modelessRegistry', '../flowTerminal/state', '@/features/project/windowState', '@/core/display/fontScale',
    '@/features/settings/preferences/preferencesWindow',
  ],
  'rightDockTools.ts': ['@/features/settings/preferences/designerViewSettings'],
  'taskbarIcons.ts': ['@/core/overlay/modelessRegistry'],
  'useDesignerRestore.ts': ['@/features/ai'],
  'useDesignerTopBand.ts': ['@/features/settings/preferences/designerViewSettings'],
  'useDockSizes.ts': ['@/features/settings/preferences/designerViewSettings', '@/features/settings/preferences/rightDockSettings'],
  'useFlowArchive.ts': ['@/features/project/explorer/foldedProjectRoots', '../archive/flowArchiveReason'],
  'useRunResults.ts': ['@/features/ai'],
  'useShellCenter.ts': ['@/features/ai'],
  'useShellToasts.ts': ['@/features/ai', '../center/run/v01RunControl'],
}, NOT_ALLOWED)
// Shared modules that designer files import, by file path from the designer folder.
const SHARED_TRANSPORT_BUG = importBugLines({
  'center/run/flowRunControl.ts': ['@shared/utils/uuid'],
  'flowTerminal/FlowTerminalHost.vue': ['@shared/permissions/capabilities'],
  'flowTerminal/api.ts': ['@shared/api', '@shared/apiErrors'],
  'inspector/documentRefusals.ts': ['@shared/permissions/capabilities', '@shared/permissions/denial'],
  'inspector/features/merge/useMerge.ts': ['@shared/aiProvidersChanged'],
  'inspector/features/settings/useCardSettings.ts': ['@shared/aiProvidersChanged'],
  'inspector/features/settings/useSettings.ts': ['@shared/aiProvidersChanged'],
  'resources/useGateContext.ts': ['@shared/apiErrors', '@shared/utils/uuid'],
  'shell/DesignerShell.vue': ['@shared/permissions/capabilities', '@shared/permissions/denial'],
  'shell/DesignerTaskbar.vue': ['@shared/api', '@shared/aiFinishedCardRetention'],
  'top/DesignerHeader.vue': ['@shared/productName'],
}, FORBIDDEN)
const FEATURE_SUBMODULE_BUG = importBugLines({
  'center/DesignerCenter.vue': ['@/features/conversation/flowChatActivity'],
  'center/canvas/FlowNodeCard.vue': ['@/features/documentWindow/documentWindowModel'],
  'center/flowTabConflicts.ts': ['@/features/project/projectEvents'],
  'center/graph/commandCardView.ts': ['@/features/project/types'],
  'center/graph/flowGraphSource.ts': ['@/features/project/flowRunApi'],
  'center/graph/serverFlowGraphSource.ts': ['@/features/project/flowRunApi'],
  'center/run/flowRunControl.ts': ['@/features/project/flowRunApi'],
  'center/run/flowRunControlTypes.ts': ['@/features/project/flowRunApi'],
  'inspector/features/ai/AiInvocations.vue': ['@/features/ai'],
  'inspector/features/ai/useAiInvocations.ts': ['@/features/project/aiInvocationsApi'],
  'inspector/features/settings/SettingsTab.vue': ['@/features/ai'],
  'inspector/features/taskCard/ReflectionLine.vue': ['@/features/reflectionWindow'],
  'shell/DesignerRightDock.vue': [
    '@/features/attachmentRequests/AttachmentRequestBulkBar.vue', '@/features/attachmentRequests/AttachmentRequestItem.vue',
    '@/features/evidenceDeleteRequests/EvidenceDeleteRequestBulkBar.vue', '@/features/evidenceDeleteRequests/EvidenceDeleteRequestItem.vue',
  ],
  'shell/DesignerShell.vue': [
    '@/features/ai', '@/features/ai', '@/features/settings/preferences/PreferencesWindow.vue', '@/features/settings/preferences/preferencesWindow',
    '@/features/settings/preferences/fontScaleSettings', '@/features/settings/preferences/designerViewSettings', '@/features/settings/preferences/rightDockSettings',
  ],
  'shell/DesignerTaskbar.vue': [
    '@/features/ai', '@/features/settings/windows/MeThemeWindow.vue', '@/features/settings/windows/MeAgentsWindow.vue', '@/features/settings/windows/MeAccountWindow.vue',
    '@/features/settings/windows/MeSecurityWindow.vue', '@/features/project/windowState', '@/features/settings/preferences/preferencesWindow',
  ],
  'shell/rightDockTools.ts': ['@/features/settings/preferences/designerViewSettings'],
  'shell/useDesignerRestore.ts': ['@/features/ai'],
  'shell/useDesignerTopBand.ts': ['@/features/settings/preferences/designerViewSettings'],
  'shell/useDockSizes.ts': ['@/features/settings/preferences/designerViewSettings', '@/features/settings/preferences/rightDockSettings'],
  'shell/useRunResults.ts': ['@/features/ai'],
  'shell/useShellCenter.ts': ['@/features/ai'],
  'shell/useShellToasts.ts': ['@/features/ai'],
}, FORBIDDEN)
const SHELL_SHARED_BUG = importBugLines({
  'DesignerShell.vue': ['@shared/permissions/capabilities', '@shared/permissions/denial'],
  'DesignerTaskbar.vue': ['@shared/api', '@shared/aiFinishedCardRetention'],
}, FORBIDDEN)
const SHELL_STORAGE_BUG = [
  "runFailureToast.ts: persistence in the shell ('sessionStorage')", "useDesignerRestore.ts: persistence in the shell ('localStorage')",
  "useShellToasts.ts: persistence in the shell ('sessionStorage')",
]

describe('designer shell boundaries', () => {
  const shellStorageLines = () => textViolations(shellFiles(), [{ pattern: /localStorage|sessionStorage/, reason: 'persistence in the shell' }])

  it('excepts a shared pure edge only for the exact inspector paths of the table', () => {
    const spec = '@shared/utils/reviewCountChoices'
    for (const file of ['cardRolesModel.ts', 'settingsModel.ts', 'useSettingsFieldText.ts']) {
      expect(sharedPureEdge(`inspector/features/settings/${file}`, spec)).toBe(true)
    }
    // The same relative key outside inspector/, another file, and another shared module are all still violations.
    expect(sharedPureEdge('features/settings/cardRolesModel.ts', spec)).toBe(false)
    expect(sharedPureEdge('shell/features/settings/cardRolesModel.ts', spec)).toBe(false)
    expect(sharedPureEdge('inspector/features/settings/otherModel.ts', spec)).toBe(false)
    expect(sharedPureEdge('inspector/features/settings/cardRolesModel.ts', '@shared/api')).toBe(false)
  })

  it.fails('product bug: designer files import shared transport modules', () => {
    expect(splitViolations(importViolations(designerFiles(), { forbidden: /^@shared\//, except: sharedExcept }), SHARED_TRANSPORT_BUG).known).toEqual([])
  })

  it('imports no shared transport module in the designer, apart from the known imports', () => {
    expect(splitViolations(importViolations(designerFiles(), { forbidden: /^@shared\//, except: sharedExcept }), SHARED_TRANSPORT_BUG).rest).toEqual([])
  })

  it.fails('product bug: designer files import sub-modules of project, conversation, documentWindow and other features beyond the allowed surfaces', () => {
    expect(splitViolations(importViolations(designerFiles(), { forbidden: FEATURE_SUBMODULES, except: inOutsideParts }), FEATURE_SUBMODULE_BUG).known).toEqual([])
  })

  const USER_NAMES_IMPORT_BUG = ["inspector/features/testSpec/windows/userNames.ts: import '@/features/settings/api' is forbidden here"]
  it.fails('product bug: recorded user names imports the settings feature implementation', () => {
    expect(splitViolations(importViolations(designerFiles(), { forbidden: FEATURE_SUBMODULES, except: inOutsideParts }), USER_NAMES_IMPORT_BUG).known).toEqual([])
  })

  it('imports only the allowed surfaces of other features in the designer, apart from the known imports', () => {
    expect(splitViolations(importViolations(designerFiles(), { forbidden: FEATURE_SUBMODULES, except: inOutsideParts }), [...FEATURE_SUBMODULE_BUG, ...USER_NAMES_IMPORT_BUG]).rest).toEqual([])
  })

  it('imports no store, request library or router in the designer', () => {
    expect(importViolations(designerFiles(), { forbidden: /^axios$|^pinia$|^vue-router$/, except: inOutsideParts })).toEqual([])
  })

  it('has no base branch name literal or fallback in the designer, the files part or the project api', () => {
    const files = [...designerFiles(), ...readFolder(srcRoot, 'features/files'), ...readFiles(srcRoot, ['features/project/api.ts'])]
    expect(textViolations(files, [
      { pattern: /['"`]main['"`]/, reason: 'branch name literal' },
      { pattern: /(\|\||\?\?)\s*['"`](master|develop|trunk|v\d[\w.]*)['"`]/, reason: 'branch name fallback' },
    ])).toEqual([])
  })

  it('keeps the toolbar, scope, filter, tree, folder and file split of the explorer and shares only thin row primitives', () => {
    const owned = /^(features\/designer\/(fileExplorer\/|index\.ts$)|components\/explorer\/)/
    const shared = readFolder(srcRoot, 'components/explorer')
    const names = [
      ...designerFiles().map((file) => `${DESIGNER}/${file.path}`),
      ...shared.map((file) => `components/explorer/${file.path}`),
    ].filter((name) => owned.test(name))
    expect(listDifference(names, [
      'features/designer/index.ts',
      'components/explorer/ExplorerIcon.vue',
      'components/explorer/ExplorerRowFrame.vue',
      'components/explorer/TreeCaret.vue',
    ])).toEqual([])
    expect(importViolations(shared, { allowed: [] })).toEqual([])
  })

  it.fails('product bug: the shell folder holds twelve files beyond its list (taskbar, restore, top band and other helpers)', () => {
    expect(splitViolations(listDifference(directFiles(srcRoot, SHELL), SHELL_FILES), SHELL_FILE_BUG).known).toEqual([])
  })

  it('holds every file of the shell list and no other file beyond the twelve known ones', () => {
    expect(splitViolations(listDifference(directFiles(srcRoot, SHELL), SHELL_FILES), SHELL_FILE_BUG).rest).toEqual([])
  })

  it.fails('product bug: shell files import fontScale, inspector, center and other modules beyond the allowed list', () => {
    expect(splitViolations(importViolations(shellFiles(), { allowed: SHELL_IMPORTS, except: shellExceptions }), SHELL_IMPORT_BUG).known).toEqual([])
  })

  it('imports only the allowed modules in the shell files, apart from the known imports', () => {
    expect(splitViolations(importViolations(shellFiles(), { allowed: SHELL_IMPORTS, except: shellExceptions }), SHELL_IMPORT_BUG).rest).toEqual([])
  })

  it('never reaches explorer, palette or part internals or the designer index', () => {
    expect(importViolations(shellFiles(), {
      forbidden: /projectExplorer\/(?!ProjectExplorer\.vue$|projectExplorerTree$)|fileExplorer\/(?!DesignerFileExplorer\.vue$)|designer\/shared\/|palette\/(?!PalettePanel\.vue$|paletteCatalog$)|features\/(conversation|git)\/|^\.\.\/index$|^\.\.$|@\/features\/designer/,
    })).toEqual([])
  })

  it.fails('product bug: DesignerShell.vue and DesignerTaskbar.vue import shared permissions and transport modules', () => {
    expect(splitViolations(importViolations(shellFiles(), { forbidden: /^@shared\// }), SHELL_SHARED_BUG).known).toEqual([])
  })

  it('imports no shared module in the shell files, apart from the known imports', () => {
    expect(splitViolations(importViolations(shellFiles(), { forbidden: /^@shared\// }), SHELL_SHARED_BUG).rest).toEqual([])
  })

  it('imports no router, store, request library, project transport or split pane in the shell', () => {
    expect(importViolations(shellFiles(), { forbidden: /^vue-router$|^pinia$|^axios$|features\/project\/(api|store|types)|ResizablePane|SplitPane/ })).toEqual([])
  })

  it.fails('product bug: runFailureToast.ts, useDesignerRestore.ts and useShellToasts.ts keep state in local or session storage', () => {
    expect(splitViolations(shellStorageLines(), SHELL_STORAGE_BUG).known).toEqual([])
  })

  it('keeps state out of local and session storage in every other shell file', () => {
    expect(splitViolations(shellStorageLines(), SHELL_STORAGE_BUG).rest).toEqual([])
  })

  it('defines no store in the shell', () => {
    expect(textViolations(shellFiles(), [{ pattern: /defineStore/, reason: 'a store in the shell' }])).toEqual([])
  })

  it('lets the router reach the shell only through the designer public surface, loaded on demand', () => {
    const router = readSource(srcRoot, 'app/router/index.ts')
    expect(importRefs(router).filter((ref) => ref.spec === '@/features/designer')).toHaveLength(1)
    expect(importSpecifiers(router)).not.toContain('@/features/designer')
    expect(moduleSpecifiers(router).filter((spec) => /features\/designer\/shell/.test(spec))).toEqual([])
  })

  it('pins each body resize handle to its own dock column with both grid lines', () => {
    const body = readSource(srcRoot, `${SHELL}/DesignerBody.vue`)
    expect(ruleViolations('DesignerBody.vue', body, ruleBodyOf('.designer-body-resize.is-'), [
      { selector: 'left', has: [/grid-column:\s*1\s*\/\s*2\s*;/] },
      { selector: 'right', has: [/grid-column:\s*3\s*\/\s*4\s*;/] },
    ])).toEqual([])
  })
})
