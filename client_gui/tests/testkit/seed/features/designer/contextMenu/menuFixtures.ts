// Targets, models and command lists for the Designer context menu parts, shared by the menu part specs.
import { DEFAULT_PALETTE_ITEMS, paletteItemDefinition } from '@/features/palette/paletteCatalog'
import { COMMANDS, type MenuAction, type MenuItem, type MenuTarget } from '@/features/designer/contextMenu/types'
import { projectTreeMenu } from '@/features/designer/contextMenu/projectTreeMenu'
import { fileExplorerMenu, type FileAvailability } from '@/features/designer/contextMenu/fileExplorerMenu'
import { flowTabMenu } from '@/features/designer/contextMenu/flowTabMenu'
import { canvasMenu } from '@/features/designer/contextMenu/canvasMenu'
import { paletteMenu } from '@/features/designer/contextMenu/paletteMenu'

const labels = ['기본 설계', '프로토콜', '로직', 'DB설계', '조사', '작업', '테스트', '확인', '실행']
export const definitions = DEFAULT_PALETTE_ITEMS.map((item, i) => paletteItemDefinition(item, labels[i]))
export const targets: MenuTarget[] = [
  { kind: 'project', projectId: 'p' },
  { kind: 'group', projectId: 'p', groupId: 'g' },
  { kind: 'flow', projectId: 'p', groupId: 'g', flowId: 'f' },
  { kind: 'folder', projectId: 'p', flowId: 'f', path: 'src', root: false, commit: 'c' },
  { kind: 'file', projectId: 'p', flowId: 'f', path: 'src/a', change: 'M', commit: 'c' },
  { kind: 'tab', flowId: 'f', tabIds: ['f', 'other'] },
  { kind: 'canvas', flowId: 'f', screen: { x: 2, y: 3 }, canvas: { x: 20, y: 30 } },
  { kind: 'node', flowId: 'f', nodeId: 'n' },
  { kind: 'multi', flowId: 'f', nodeId: 'n', selectedNodeIds: ['n2', 'n'] },
  { kind: 'edge', flowId: 'f', edgeId: 'e' },
  { kind: 'palette', definitionId: 'task' },
]
export const fileAvailable: FileAvailability = {
  expanded: false, canMutate: true, virtualDeleted: false, canRead: true, git: 'linked',
  hasChanges: true, hasHeadChanges: true, trackedInHead: true,
}
export function modelFor(target: MenuTarget, connected = COMMANDS as readonly typeof COMMANDS[number][], overrides = {}) {
  switch (target.kind) {
    case 'project': case 'group': case 'flow':
      return projectTreeMenu({ target, connected, available: { currentProject: true, disposed: false, ...overrides } })
    case 'folder': case 'file':
      return fileExplorerMenu({ target, connected, available: { ...fileAvailable, ...overrides } })
    case 'tab':
      return flowTabMenu({ target, connected, available: { openTabIds: ['f', 'other'], ...overrides } })
    case 'palette':
      return paletteMenu({ target, connected, available: { canPlace: true, ...overrides } })
    default:
      return canvasMenu({ target, connected, definitions, available: { editable: true, hasSaveTarget: true,
        canSelectAll: true, graphReady: true, canPaste: true, writable: true, structureEditable: true, definitionExists: true, progressed: false, ...overrides } })
  }
}
export const actions = (items: readonly MenuItem[]): MenuAction[] => items.flatMap((item) =>
  item.kind === 'separator' ? [] : item.kind === 'submenu' ? item.children.filter((child): child is MenuAction => child.kind === 'action') : [item])
export const firstConnected = [
  'project.newGroup', 'group.newFlow', 'folder.open', 'tab.close', 'tab.closeOthers', 'tab.closeAll',
  'canvas.addCard', 'canvas.selectAll', 'node.delete', 'edge.disconnect', 'palette.addCard',
] as const

// 13 run (the first 11 plus the 2 alignment commands), 11 awaiting wiring, 14 unimplemented: 38 commands.
// `connectedNow` stays the 13 client paths: the part contract (and a host that lends no server path) shows the 11
// commands that need the server as awaiting integration with it.
export const arrangeConnected = ['canvas.arrange', 'multi.arrange'] as const
export const connectedNow = [...firstConnected, ...arrangeConnected] as const
export const plannedCommands = [
  'group.rename', 'flow.rename', 'flow.delete', 'folder.newFolder', 'folder.newFile', 'folder.download',
  'folder.upload', 'folder.delete', 'file.download', 'file.git.changes', 'file.delete',
] as const
// The Designer Shell connects those 11 through their existing server contracts: 24 run, 14 unimplemented.
export const serverConnected = plannedCommands
export const connectedAll = [...connectedNow, ...serverConnected] as const
export const unimplementedCommands = [
  'folder.rename', 'folder.git.changes', 'folder.git.revert', 'folder.git.history',
  'file.open', 'file.rename', 'file.git.revert', 'file.git.history', 'canvas.paste', 'node.detail', 'node.copy',
  'multi.editSettings', 'multi.copy', 'multi.delete',
] as const
/** The Edit menu's alignment / layout groups as the connector hands them to the Canvas part. */
export const arrangeGroups = [
  ['edit.align-left', 'edit.align-center', 'edit.align-right'],
  ['edit.align-top', 'edit.align-middle', 'edit.align-bottom'],
  ['edit.distribute-horizontal', 'edit.distribute-vertical'],
] as const
export function arrangeChoices(disabled: (command: string) => boolean = () => false) {
  return arrangeGroups.map((group) => group.map((command) => ({ command, label: command.slice(5), disabled: disabled(command) })))
}
