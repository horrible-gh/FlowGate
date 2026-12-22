import { describe, expect, it } from 'vitest'
import { importBugLines, listDifference, NOT_ALLOWED, readFiles, readFolder, readSource, splitViolations } from '@testkit/rules/folderRules'
import {
  addedRoutes, commandList, commandMentionViolations, CONTEXT_MENU_KEY, menuConnectorViolations, menuInstallViolations, menuPartViolations,
} from '@testkit/rules/designerRules'
import { realRoots } from '@testkit/rules/sourceFiles'
import { textExpectationViolations } from '@testkit/rules/styleRules'

const { srcRoot } = realRoots
const MENU = 'features/designer/contextMenu'
const ATTACH = `${MENU}/attach`
const CONNECTOR = `${ATTACH}/designerMenuConnector.ts`
const SHELL = 'features/designer/shell/DesignerShell.vue'
const COMMANDS_MARKER = '// ── Group / Flow / source file commands'
const connectorText = () => readSource(srcRoot, CONNECTOR)
const menuLines = () => menuPartViolations(readFolder(srcRoot, MENU, { recursive: false }))
const connectorLines = () => menuConnectorViolations(readFolder(srcRoot, ATTACH, { recursive: false }), [
  'DesignerMenuActions.vue', 'actionMessages.ts', 'designerMenuConnector.ts', 'menuActions.ts',
])

// The exact lines of each known bug. A line that is not listed here is a new violation: it stays in the rest of its judgment,
// and the plain check of that judgment must hold it to an empty list.
const MENU_IMPORT_BUG = importBugLines({ 'DesignerContextMenu.vue': ['@/core/display/fontScale'] }, NOT_ALLOWED)
const CONNECTOR_FILE_BUG = ['connector files unexpected: menuActionRefusalText.ts', 'connector files unexpected: useMenuActionDiffView.ts']
const CONNECTOR_SIBLING_BUG = importBugLines({ 'DesignerMenuActions.vue': ['./menuActionRefusalText', './useMenuActionDiffView'] }, NOT_ALLOWED)
const CONNECTOR_IMPORT_BUG = importBugLines({
  'designerMenuConnector.ts': ['@/features/project/cardIds', '../../center/canvas/lineBands', '../../archive/flowArchiveReason'],
}, NOT_ALLOWED)
const CONNECTOR_PROJECT_BUG = ["designerMenuConnector.ts: uses '@/features/project'"]
const CONNECTOR_BUGS = [...CONNECTOR_FILE_BUG, ...CONNECTOR_SIBLING_BUG, ...CONNECTOR_IMPORT_BUG, ...CONNECTOR_PROJECT_BUG]

// The seven listed routes of the source commands, in order, and the two requests (three routes) that are added beyond them.
const SOURCE_COMMANDS = 'features/project/sourceMutationApi.ts'
const LISTED_ROUTES = [
  'patchRequest ${projectPath(projectId)}/modules/${encodeURIComponent(moduleName)}',
  'putRequest /api/v1/groups/${encodeURIComponent(flowId)}',
  'postRequest /api/v1/groups/${encodeURIComponent(flowId)}/dispose',
  'postRequest /api/v1/storage/${kind}',
  "downloadBlobRequest ${projectPath(projectId)}/files/${kind === 'file' ? 'download' : 'download-zip'}",
  'postFormRequest ${projectPath(projectId)}/files/upload',
  'api.delete ${projectPath(projectId)}/files',
]
const ADDED_ROUTES = [
  "postRequest ${projectPath(projectId)}/modules/${encodeURIComponent(moduleName)}/${archived ? 'archive' : 'restore'}",
  'api.delete ${projectPath(projectId)}/modules/${encodeURIComponent(moduleName)}',
]
// The commands live in their own file, under the same section marker.
const sourceRoutes = () => splitViolations(addedRoutes(readSource(srcRoot, SOURCE_COMMANDS), COMMANDS_MARKER), ADDED_ROUTES)

// The five areas reach the menu only through the injection key.
const AREA_FILES = [
  'features/designer/center/FlowTabStrip.vue',
  'features/designer/center/canvas/FlowCanvas.vue',
  'features/designer/palette/PalettePanel.vue',
  'features/project/explorer/ProjectExplorer.vue',
  'features/files/DesignerFileExplorer.vue',
]
// The one mobile file that draws the same menu: its list, its texts and its windows, and nothing else of the folder.
const MOBILE_READER = {
  path: 'app/mobile/useMobileTreeMenu.ts',
  imports: ['messages', 'projectTreeMenu', 'types', 'attach/menuActions', 'attach/DesignerMenuActions.vue'].map((name) => `@/${MENU}/${name}`),
}

const FIRST_STEP = [
  'project.newGroup', 'group.newFlow', 'folder.open', 'tab.close', 'tab.closeOthers', 'tab.closeAll',
  'canvas.addCard', 'canvas.selectAll', 'node.delete', 'edge.disconnect', 'palette.addCard',
]
const ARRANGE = ['canvas.arrange', 'multi.arrange']
// Card edit commands that run on the center session's own paths.
const CARD_EDIT = [
  'node.detail', 'node.copy', 'multi.copy', 'canvas.paste', 'multi.delete', 'multi.editSettings',
  'multi.holdSet', 'multi.holdRelease', 'multi.discard',
]
const SERVER = [
  'group.rename', 'flow.rename', 'flow.delete', 'folder.newFolder', 'folder.newFile', 'folder.download',
  'folder.upload', 'folder.delete', 'file.download', 'file.git.changes', 'file.delete',
]
const NOT_CONNECTED = [
  'folder.rename', 'folder.git.changes', 'folder.git.revert', 'folder.git.history',
  'file.open', 'file.rename', 'file.git.revert', 'file.git.history',
]

const sameWords = (actual: readonly string[], expected: readonly string[]): string[] => listDifference([...actual].sort(), [...expected].sort())

describe('designer context menu boundaries', () => {
  it.fails('product bug: DesignerContextMenu.vue imports core/display/fontScale', () => {
    expect(splitViolations(menuLines(), MENU_IMPORT_BUG).known).toEqual([])
  })

  it('keeps the menu folder free of any request, store or storage use and of imports beyond that one', () => {
    expect(splitViolations(menuLines(), MENU_IMPORT_BUG).rest).toEqual([])
  })

  it('is installed by the designer shell only; the five areas reach it through the injection key, and one mobile file reads its listed modules', () => {
    expect(menuInstallViolations(
      srcRoot, MENU, SHELL, ['../contextMenu/DesignerContextMenu.vue', '../contextMenu/attach/designerMenuConnector'], AREA_FILES, MOBILE_READER,
    )).toEqual([])
    expect(connectorText()).toContain(`export const DESIGNER_CONTEXT_MENU = ${CONTEXT_MENU_KEY}`)
  })

  it.fails('product bug: the connector folder holds two files beyond its list', () => {
    expect(splitViolations(connectorLines(), CONNECTOR_FILE_BUG).known).toEqual([])
  })

  it.fails('product bug: DesignerMenuActions.vue imports the two files that are beyond the connector list', () => {
    expect(splitViolations(connectorLines(), CONNECTOR_SIBLING_BUG).known).toEqual([])
  })

  it.fails('product bug: designerMenuConnector.ts imports project cardIds, center line bands and the archive reason beyond the allowed list', () => {
    expect(splitViolations(connectorLines(), CONNECTOR_IMPORT_BUG).known).toEqual([])
  })

  it.fails('product bug: the connector imports the project feature, which the connector rule reads as a request path', () => {
    expect(splitViolations(connectorLines(), CONNECTOR_PROJECT_BUG).known).toEqual([])
  })

  it('keeps the connector to its listed files and imports and free of any other request, store, storage, revert or dynamic import path', () => {
    expect(splitViolations(connectorLines(), CONNECTOR_BUGS).rest).toEqual([])
  })

  it.fails('product bug: the source command file adds module archive, restore and delete requests beyond the seven listed routes', () => {
    expect(sourceRoutes().known).toEqual([])
  })

  it('keeps the seven listed routes of the source commands, in order, and adds no route beyond the two known requests', () => {
    expect(sourceRoutes().rest).toEqual(LISTED_ROUTES)
  })

  it('sends the group id with each source command and reaches no branch, document delete or group delete path', () => {
    const commands = readSource(srcRoot, SOURCE_COMMANDS)
    expect(textExpectationViolations('sourceMutationApi.ts', commands.slice(commands.indexOf(COMMANDS_MARKER)), {
      has: [/form\.append\('group_id', flowId\)/],
      counts: [{ pattern: /group_id: flowId/, times: 3 }],
    })).toEqual([])
    for (const [label, text] of [['api.ts', readSource(srcRoot, 'features/project/api.ts')], ['sourceMutationApi.ts', commands]] as const) {
      expect(textExpectationViolations(label, text, { lacks: [/git\/branches|\/documents\/[^`'"]*delete|hard_delete|api\.delete\(`\/api\/v1\/groups/i] })).toEqual([])
    }
  })

  it('hands the server commands to the menu from the shell and mounts the command dialogs once', () => {
    expect(textExpectationViolations(SHELL, readSource(srcRoot, SHELL), { has: [/server: menuServer/], counts: [{ pattern: /<component :is="contextMenu\.dialogs"/, times: 1 }] })).toEqual([])
  })

  it('connects the first step, arrange, card edit and server commands, and lists each group exactly', () => {
    const text = connectorText()
    expect(sameWords(commandList(text, 'FIRST_STEP_COMMANDS'), FIRST_STEP)).toEqual([])
    expect(sameWords(commandList(text, 'ARRANGE_COMMANDS'), ARRANGE)).toEqual([])
    expect(sameWords(commandList(text, 'CARD_EDIT_COMMANDS'), CARD_EDIT)).toEqual([])
    expect(sameWords(commandList(text, 'CLIENT_COMMANDS'), [...FIRST_STEP, ...ARRANGE, ...CARD_EDIT])).toEqual([])
    expect(sameWords(commandList(text, 'SERVER_COMMANDS'), SERVER)).toEqual([])
    expect(sameWords(commandList(text, 'CONNECTED_COMMANDS'), [...FIRST_STEP, ...ARRANGE, ...CARD_EDIT, ...SERVER])).toEqual([])
    expect(commandList(text, 'CONNECTED_COMMANDS')).toHaveLength(33)
  })

  it('has no execute path for the commands that are not connected: no request leaves for them and no api is reachable', () => {
    const files = readFiles(srcRoot, [CONNECTOR, `${ATTACH}/DesignerMenuActions.vue`, `${ATTACH}/menuActions.ts`])
    expect(commandMentionViolations(files, NOT_CONNECTED)).toEqual([])
    // Alignment runs the edit menu path the shell lends; the connector has no arrange logic and does not import the top menu.
    expect(textExpectationViolations(CONNECTOR, files[0]!.text, { lacks: [/arrangeSelection|arrangeNodes\(|from '\.\.\/\.\.\/top\//] })).toEqual([])
    expect(textExpectationViolations(SHELL, readSource(srcRoot, SHELL), {
      has: [/groups: DESIGNER_ARRANGE_GROUPS/, /isMenuCommandEnabled\(command, runPhase\.value, menuTargets\.value\)/, /onTopCommand\(command\)/],
    })).toEqual([])
  })

  it('reuses the overlay focus and z-index helpers and the theme variables with locally owned translations', () => {
    expect(textExpectationViolations('host.ts', readSource(srcRoot, `${MENU}/host.ts`), { has: ['core/overlay/focusReturn', 'core/overlay/zIndex'] })).toEqual([])
    const view = readSource(srcRoot, `${MENU}/DesignerContextMenu.vue`)
    expect(textExpectationViolations('DesignerContextMenu.vue', view, { has: ["useScope: 'local'", 'inheritLocale: true'] })).toEqual([])
    expect(textExpectationViolations('DesignerContextMenu.vue style', view.split('<style scoped>')[1] ?? '', { has: ['var(--fg2-'], lacks: [/#[\da-f]{3,8}\b|rgba?\(|hsla?\(/i] })).toEqual([])
  })
})
