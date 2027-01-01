// the Designer context menu attached (D 2 step-A):
// the one menu host of the Designer Shell and the connectors of its five areas — ① project tree, ② file explorer,
// ③ Flow tab strip, ④ Canvas, ⑤ Palette card. An area hands over the event and the real ids it holds (row kind,
// node path, flowId, card / edge id, palette definition); the connector builds the snapshot and the availability,
// asks the independent part for the items and opens the menu through the entry rule. Opening reads state only:
// selection, select mode, active Flow / tab, expansion, view, positions and the save / undo queues stay as they are.
//
// A chosen command runs only after the connector built the same menu again from the state of that moment: the
// target must still be there in the same scope (project, active Flow, the Canvas selection and select mode seen at
// open) and the item must still be enabled — the snapshot's availability is never the reason to run. Each command
// runs through the existing path (the Shell's create dialogs and Edit › Select all, the Center session's closeFlow /
// dropOnCanvas / removeNode / removeEdge / chooseCardMenu, the File Explorer's folder expansion, the Palette
// selection the Canvas click places). The card's existing run menu is carried into the single card menu
// so one menu is ever open on a card.
//
// the 11 first-step commands (initial wiring) and alignment · layout / alignment are
// connected (CLIENT_COMMANDS, 13); every other item of the mockup's 40 is shown disabled where the mockup puts it —
// awaiting integration for the 11 2-B commands, unimplemented for the 14 others (F162 removed Project / Group Information) — and never reaches an execute path here (no request,
// no API call). So the Flow row, the file row, the root folder and a card of a multi-selection open their menus now.
// The multi-selection menu takes no single card command and no run item (§3.6), and changes no selection. alignment · layout
// and alignment open the Edit menu's alignment / layout commands (the Shell's DESIGNER_ARRANGE_GROUPS, its isMenuCommandEnabled
// and its onTopCommand → center.arrangeNodes); no arrange logic of its own.
//
// the 11 2-B commands are connected through the existing server
// contracts the Shell lends (`server`, features/project → the v0.1 routes): Rename (Group / Flow), Flow Delete = the
// existing dispose (DC), New folder / New file, Download folder / Upload / Delete, Download file / Git › Review changes / Delete. A chosen
// one opens its window (DesignerMenuActions) with the target the menu saw; right before the request the window builds the
// menu again from now, so a target that left its scope or an item no longer enabled (canMutate, virtual deleted node,
// read permission, Git state) runs nothing. The connector itself still calls no API. Without `server` (a host that lends
// none) the 11 stay awaiting integration. Flow Delete never deletes permanently; no document or branch delete exists here.
//
// The areas reach this through `provide` / `inject` under DESIGNER_CONTEXT_MENU (no import of this folder), so an
// area mounted outside the Designer Shell keeps its old behaviour.
//
// while the Designer is mounted the browser's own menu never shows (the mockup v2 rule; the
// entry's native-menu block on the document) — a place with no target, a target with no item and an excluded one show
// nothing; only editable areas keep the browser menu. The menu targets and their items are not changed by this.

import { markRaw, onBeforeUnmount, onMounted, provide, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { DesignerCenterSession } from '../../center/designerCenterSession'
import type { FlowGraph } from '../../center/graph/flowGraph'
import { isEdgeProgressed } from '../../center/graph/edgeProgress'
import { cardCopyId } from '@/features/project/cardIds'
import { isEdgeProtected } from '../../center/run/flowRunLock'
import { continueLineChoice, continueLineMovesStarted } from '../../center/canvas/lineBands'
import type { FlowCardMenuItem, FlowCardMenuKey } from '../../center/run/flowCardMenu'
import {
  DEFAULT_PALETTE_ITEMS,
  JOIN_CARD_LABEL_KEY,
  JOIN_PALETTE_ITEM,
  SUBFLOW_CARD_LABEL_KEY,
  SUBFLOW_PALETTE_ITEM,
  PALETTE_DRAG_MIME,
  paletteItemDefinition,
  type PaletteItemDefinition,
} from '@/features/palette/paletteCatalog'
import { canvasMenu, canvasNodeTarget, type ArrangeChoice, type CardRunItem } from '../canvasMenu'
import { attachNativeMenuBlock, openContextMenu } from '../entry'
import { fileExplorerMenu, type FileAvailability } from '../fileExplorerMenu'
import { flowTabMenu } from '../flowTabMenu'
import { attachRightButtonGuard } from '../gesture'
import { createDesignerMenuHost, type DesignerMenuHost } from '../host'
import { paletteMenu } from '../paletteMenu'
import { isUngroupedBucket, projectTreeMenu } from '../projectTreeMenu'
import { flowArchiveReason } from '../../archive/flowArchiveReason'
import { SUBFLOW_COMMANDS } from '../types'
import type {
  CanvasTarget,
  CardRunCommand,
  CommandRequest,
  FileTarget,
  MenuCommand,
  MenuItemCommand,
  MenuModel,
  Point,
  ProjectTarget,
} from '../types'
import DesignerMenuActions, { type DesignerMenuActionsHandle } from './DesignerMenuActions.vue'
import type { DesignerMenuServerDeps, MenuActionCompare, MenuActionTarget, PendingMenuAction } from './menuActions'
export type { DesignerMenuServerDeps } from './menuActions'

/** The injection key the five areas use (`inject(Symbol.for('flowgate.designer.contextMenu'), null)`). */
export const DESIGNER_CONTEXT_MENU = Symbol.for('flowgate.designer.contextMenu')

/** §5.3 1 phase integration (2-A). */
export const FIRST_STEP_COMMANDS: readonly MenuCommand[] = Object.freeze([
  'project.newGroup', 'group.newFlow', 'folder.open', 'tab.close', 'tab.closeOthers', 'tab.closeAll',
  'canvas.addCard', 'canvas.selectAll', 'node.delete', 'edge.disconnect', 'palette.addCard',
])
/** alignment · layout / alignment through the Edit menu's alignment / layout commands. */
export const ARRANGE_COMMANDS: readonly MenuCommand[] = Object.freeze(['canvas.arrange', 'multi.arrange'])
/** View details, Copy / Paste, and a multi-selection's Delete / Edit common settings / Hold / Discard (the Center session's paths). */
export const CARD_EDIT_COMMANDS: readonly MenuCommand[] = Object.freeze([
  'node.detail', 'node.copy', 'multi.copy', 'canvas.paste', 'multi.delete', 'multi.editSettings',
  'multi.holdSet', 'multi.holdRelease', 'multi.discard',
])
/** The commands that run on client paths alone (1 phase 11 + alignment 2 + card edit). */
export const CLIENT_COMMANDS: readonly MenuCommand[] = Object.freeze([...FIRST_STEP_COMMANDS, ...ARRANGE_COMMANDS, ...CARD_EDIT_COMMANDS])
/** the 11 existing server contracts, run through the windows and the Shell's `server`. */
export const SERVER_COMMANDS: readonly MenuCommand[] = Object.freeze([
  'group.rename', 'flow.rename', 'flow.delete', 'folder.newFolder', 'folder.newFile', 'folder.download',
  'folder.upload', 'folder.delete', 'file.download', 'file.git.changes', 'file.delete',
])
/** The commands that run (24); the other 14 of the 38 are shown disabled as unimplemented. */
export const CONNECTED_COMMANDS: readonly MenuCommand[] = Object.freeze([...CLIENT_COMMANDS, ...SERVER_COMMANDS])
const SERVER_SET: ReadonlySet<string> = new Set(SERVER_COMMANDS)

// a discarded card's Delete is not a run item here: this card menu has the Canvas card delete (node.delete).
type RunMenuKey = Exclude<FlowCardMenuKey, 'delete'>
const RUN_COMMANDS: Readonly<Record<RunMenuKey, CardRunCommand>> = {
  switch_to_bug: 'node.run.switchToBug',
  switch_to_requirement: 'node.run.switchToRequirement',
  hold_set: 'node.run.holdSet',
  hold_release: 'node.run.holdRelease',
  time_machine: 'node.run.timeMachine',
  discard: 'node.run.discard',
  discard_cancel: 'node.run.discardCancel',
}
const RUN_KEYS = Object.fromEntries(Object.entries(RUN_COMMANDS).map(([key, command]) => [command, key])) as Record<CardRunCommand, RunMenuKey>

export type ProjectRowRef =
  | { readonly kind: 'project'; readonly projectId: string; readonly more?: boolean }
  | { readonly kind: 'group'; readonly projectId: string; readonly groupId: string; readonly archived?: boolean; readonly flowTotal?: number }
  | { readonly kind: 'flow'; readonly projectId: string; readonly groupId: string; readonly flowId: string }


/** ② A File Explorer row (or its blank area, the root folder). `available` reads the explorer now; null = gone. */
export interface FileMenuEntry {
  readonly target: FileTarget
  readonly available: () => FileAvailability | null
  /** Unfolds the folder through the explorer's own expansion; whether it did. */
  readonly expand?: () => boolean
  /** The comparison the explorer's change list was made on now; null without one. */
  readonly compare?: () => MenuActionCompare | null
  readonly fallback?: HTMLElement | null
}

export interface CanvasMenuEntry {
  readonly flowId: string
  readonly kind: 'canvas' | 'node' | 'edge'
  readonly nodeId?: string
  /** The card's own menu whatever is selected (a subflow's row in the project tree). */
  readonly alone?: boolean
  readonly edgeId?: string
  /** Blank Canvas: the Graph point under the pointer (where Add card puts the card). */
  readonly canvas?: Point
  readonly fallback?: HTMLElement | null
}

export interface PaletteMenuEntry {
  readonly definition: PaletteItemDefinition
  /** The Palette still shows the item. */
  readonly alive?: () => boolean
  readonly fallback?: HTMLElement | null
}

/** a Project root's Refresh / Close project / New group (another Project's root), run by the Explorer that shows the root. */
export interface ProjectRootActions {
  readonly refresh: () => void
  readonly close: () => void
  readonly newGroup?: () => void
}

/** What an area calls from its own contextmenu handler. Each returns whether a menu opened. */
export interface DesignerContextMenuApi {
  /** `alive` reads the Explorer's tree of now: false once the row is gone (the menu closes, nothing runs). */
  project(event: MouseEvent, row: ProjectRowRef, fallback?: HTMLElement | null, alive?: () => boolean, actions?: ProjectRootActions): boolean
  file(event: MouseEvent, entry: FileMenuEntry): boolean
  /** Git › Confirm changes of a changed file opened from the File Explorer (no menu); false without the server paths. */
  fileChanges(target: { projectId: string; flowId: string; path: string; compare: MenuActionCompare }, alive: () => boolean): boolean
  tab(event: MouseEvent, flowId: string | null, fallback?: HTMLElement | null): boolean
  canvas(event: MouseEvent, entry: CanvasMenuEntry): boolean
  /** A subflow's row in the project tree: its card's menu, while the Flow shows its main Canvas. */
  subflow(event: MouseEvent, row: { readonly flowId: string; readonly nodeKey: string }, fallback?: HTMLElement | null): boolean
  /** Installs the right-button gesture guard on the Canvas root; returns its disposer. */
  guardCanvas(element: HTMLElement): () => void
  palette(event: MouseEvent, entry: PaletteMenuEntry): boolean
}

/** The Edit menu's alignment / layout, lent by the Shell (its command names, rule and path). */
export interface DesignerArrangeDeps {
  /** DESIGNER_ARRANGE_GROUPS: the commands in order, one group per separator. */
  readonly groups: readonly (readonly string[])[]
  /** isMenuCommandEnabled(command, runPhase, menuTargets) of now. */
  readonly enabled: (command: string) => boolean
  /** onTopCommand(command) on the active Flow, which runs center.arrangeNodes with that kind. */
  readonly run: (flowId: string, command: string) => void
}

/** What the Shell lends the connectors: its state reads and the existing paths the commands run through. */
export interface DesignerContextMenuDeps {
  readonly center: DesignerCenterSession
  readonly projectId: () => string | null
  /** Edit › Select all is available now (the top menu's own rule). */
  readonly canSelectAll: () => boolean
  /** Edit › Select all on the active Flow (the top menu's path). */
  readonly selectAll: (flowId: string) => void
  /** File › New Group (the top menu's dialog and create path). */
  readonly openFlowBaseBranch?: (projectId: string, flowId: string) => void
  /** The Group base branch window on the row's Project. */
  readonly openGroupBaseBranch?: (projectId: string, groupId: string) => void
  /** Reads whether the Project uses Git, for a menu opened before that is known. */
  readonly readProjectGit?: (projectId: string) => Promise<unknown>
  /**
   * the card menu's Copy ID (absent: the item is not shown). It is handed the
   * card's full display id (`flowgate.v02test.F77-12`), or its document id while the card has no number.
   */
  readonly copyDocumentId?: (docId: string) => void
  readonly projectGitEnabled?: (projectId: string) => boolean | undefined
  readonly archive?: {
    read: (flowId: string) => Promise<{ archived: boolean; eligible: boolean; reason?: string | null }>
    busy: (flowId: string) => boolean
    running?: (flowId: string) => boolean
    /** on the Flow's own Project (the row's), not the active tab's. */
    archiveFlow: (projectId: string, flowId: string) => Promise<void>
    restoreFlow: (projectId: string, flowId: string) => Promise<void>
  }
  /** The New Group dialog on the row's Project. */
  readonly openGroupCreate: (projectId: string) => void
  /** The New Flow dialog with this Project and Group given explicitly (the selection is left as it is). */
  readonly openFlowCreate: (projectId: string, groupId: string) => void
  /** The Palette item becomes the Palette selection the next Canvas click places. */
  readonly selectPalette: (definition: PaletteItemDefinition) => void
  /** alignment · layout / alignment. */
  readonly arrange: DesignerArrangeDeps
  /** the 2-B server paths (absent: the 11 stay awaiting integration). */
  readonly server?: DesignerMenuServerDeps
  /** Anything whose change hides an area (Dock collapse, Explorer mode, Tool tab): the menu closes. */
  readonly layout?: () => unknown
}

interface OpenMenu {
  readonly generation: number
  /** The same menu built from the state of now; null when the target left its scope. */
  readonly build: () => MenuModel | null
  /** False once the target is gone or its scope changed (closes the menu, nothing runs). */
  readonly alive: () => boolean
  /** `recheck`: the menu built again from now still has this item (for a window that runs later). */
  readonly execute: (request: CommandRequest, recheck: () => boolean) => void
  used: boolean
}

const requestKey = (request: CommandRequest) =>
  request.definition ? `${request.command}:${request.definition.itemId}` : request.arrange ? `${request.command}:${request.arrange}` : request.command

export function useDesignerContextMenu(deps: DesignerContextMenuDeps) {
  const { t, te } = useI18n()
  const host: DesignerMenuHost = createDesignerMenuHost()
  const { center } = deps
  /** The menu the host shows now, with what it was built from (replaced on every open). */
  const open = shallowRef<OpenMenu | null>(null)
  /** What runs: the 2-B commands only while the Shell lends their server paths. */
  const connected: readonly MenuCommand[] = [...(deps.server ? CONNECTED_COMMANDS : CLIENT_COMMANDS), ...(deps.openFlowBaseBranch ? ['flow.baseBranch' as const] : []), ...(deps.openGroupBaseBranch ? ['group.baseBranch' as const] : []), ...(deps.archive ? ['flow.archive' as const, 'flow.restore' as const] : []), ...(deps.copyDocumentId ? ['node.copyId' as const] : []), ...(deps.server?.archiveGroup && deps.server?.restoreGroup ? ['group.archive' as const, 'group.restore' as const] : []), ...(deps.server?.deleteGroup ? ['group.delete' as const] : []), 'project.refresh', 'project.close']
  /** the one 2-B window open now (a new one replaces it). */
  const pending = shallowRef<PendingMenuAction | null>(null)
  let actionSeq = 0
  function openAction(target: MenuActionTarget, stillValid: () => boolean) {
    pending.value = { seq: ++actionSeq, target, stillValid }
  }

  // ── shared ────────────────────────────────────────────────────────────────────────────────────

  function show(
    event: MouseEvent,
    build: () => MenuModel | null,
    alive: () => boolean,
    execute: (request: CommandRequest, recheck: () => boolean) => void,
    fallback?: HTMLElement | null,
  ): boolean {
    const opened = openContextMenu(event, host, build(), fallback ?? undefined)
    const session = host.current.value
    if (opened && session) open.value = { generation: session.generation, build, alive, execute, used: false }
    return opened
  }

  /** The menu's `request`: built again now, run only when the target is alive and the item still enabled. */
  function run(request: CommandRequest) {
    const entry = open.value
    if (!entry || entry.used) return
    entry.used = true
    if (!entry.alive()) return
    const now = entry.build()
    if (!now || now.request(requestKey(request)) === null) return
    const key = requestKey(request)
    entry.execute(request, () => entry.alive() && (entry.build()?.request(key) ?? null) !== null)
  }

  // ── ① project tree ────────────────────────────────────────────────────────────────────────────

  function project(event: MouseEvent, row: ProjectRowRef, fallback?: HTMLElement | null, alive?: () => boolean, actions?: ProjectRootActions): boolean {
    const target: ProjectTarget = row
    const projectAt = deps.projectId()
    // The row must still be in the Explorer's tree (a re-read may have removed the Group / Flow) — §3.3, §3.4.
    const live = () => deps.projectId() === projectAt && (alive?.() ?? true)
    let archive: { archived: boolean; eligible: boolean; reason?: string | null } | null = null
    const build = () => live() ? projectTreeMenu({
      target,
      // only the Project root's New group reads it; Group / Flow rows run on their own Project.
      available: { currentProject: deps.projectId() === target.projectId,
        newGroupElsewhere: target.kind === 'project' && !!actions?.newGroup, gitEnabled: deps.projectGitEnabled?.(target.projectId),
        archived: archive?.archived,
        archiveEligible: archive?.eligible && !(target.kind === 'flow' && deps.archive?.running?.(target.flowId)),
        archiveBusy: target.kind === 'flow' ? deps.archive?.busy(target.flowId) : false,
        // why Archive is off, by the toolbar's own rule (not read yet → no tooltip).
        archiveReason: archive && target.kind === 'flow' ? flowArchiveReason(archive, !!deps.archive?.running?.(target.flowId), t, te) : undefined,
        // the Group's archive state as its row showed it when the menu opened.
        groupArchived: target.kind === 'group' ? target.archived === true : undefined,
        groupArchivable: target.kind === 'group' ? !isUngroupedBucket(target) : undefined },
      connected,
    }) : null
    const opened = show(event, build, live, (request, recheck) => {
      const scope = request.target as ProjectTarget
      if (!live()) return
      // any open root, not only the active tab's Project.
      if (request.command === 'project.refresh') { actions?.refresh(); return }
      if (request.command === 'project.close') { actions?.close(); return }
      if (request.command === 'project.newGroup' && deps.projectId() !== scope.projectId) { actions?.newGroup?.(); return }
      // Group / Flow commands run on the row's Project (scope.projectId), whichever tab is active.
      if (request.command === 'project.newGroup') deps.openGroupCreate(scope.projectId)
      else if (request.command === 'group.newFlow' && scope.kind === 'group') deps.openFlowCreate(scope.projectId, scope.groupId)
      else if (request.command === 'flow.baseBranch' && scope.kind === 'flow') deps.openFlowBaseBranch?.(scope.projectId, scope.flowId)
      else if (request.command === 'group.baseBranch' && scope.kind === 'group') deps.openGroupBaseBranch?.(scope.projectId, scope.groupId)
      else if (request.command === 'flow.archive' && scope.kind === 'flow' && recheck()) void deps.archive?.archiveFlow(scope.projectId, scope.flowId)
      else if (request.command === 'flow.restore' && scope.kind === 'flow' && recheck()) void deps.archive?.restoreFlow(scope.projectId, scope.flowId)
      // Archive Group asks first (its window); Restore Group runs at once (the Shell reports a refusal).
      else if (request.command === 'group.archive' && scope.kind === 'group') {
        openAction({ kind: 'group.archive', projectId: scope.projectId, groupId: scope.groupId }, recheck)
      } else if (request.command === 'group.restore' && scope.kind === 'group' && recheck()) void deps.server?.restoreGroup?.(scope.projectId, scope.groupId)
      // Delete Group opens its window — the confirmation of an empty Group, or the refusal with Archive instead.
      else if (request.command === 'group.delete' && scope.kind === 'group') {
        openAction({ kind: 'group.delete', projectId: scope.projectId, groupId: scope.groupId }, recheck)
      }
      else if (!SERVER_SET.has(request.command)) return
      // Rename (Group / Flow) and Flow Delete (the existing dispose, DC) open their windows on this row.
      else if (request.command === 'group.rename' && scope.kind === 'group') {
        openAction({ kind: 'group.rename', projectId: scope.projectId, groupId: scope.groupId }, recheck)
      } else if ((request.command === 'flow.rename' || request.command === 'flow.delete') && scope.kind === 'flow') {
        openAction({ kind: request.command, projectId: scope.projectId, groupId: scope.groupId, flowId: scope.flowId }, recheck)
      }
    }, fallback)
    const generation = host.current.value?.generation
    // A Project not asked about Git yet: the open menu is rebuilt once it answers — the Group's base branch joins it
    // on "yes", the Flow's base branch leaves it on "no".
    if (opened && generation !== undefined && target.kind !== 'project' && deps.readProjectGit && deps.projectGitEnabled?.(target.projectId) === undefined) {
      void deps.readProjectGit(target.projectId).then(() => {
        if (!live() || host.current.value?.generation !== generation) return
        const model = build()
        if (model) host.update(model, generation)
      }).catch(() => { /* Not known: the menu stays as it is; the next menu asks again. */ })
    }
    // Read the clicked row, independently of the toolbar's open Flow. Late replies cannot replace another menu.
    if (opened && generation !== undefined && target.kind === 'flow' && deps.archive) {
      void deps.archive.read(target.flowId).then((state) => {
        if (!live() || host.current.value?.generation !== generation) return
        archive = state
        const model = build()
        if (model) host.update(model, generation)
      }).catch(() => { /* The archive action stays disabled; opening the menu again retries. */ })
    }
    return opened
  }

  // ── ② file explorer ───────────────────────────────────────────────────────────────────────────

  function file(event: MouseEvent, entry: FileMenuEntry): boolean {
    const build = () => {
      const available = entry.available()
      return available ? fileExplorerMenu({ target: entry.target, available, connected }) : null
    }
    const flowAt = center.state.activeFlowId
    const alive = () => center.state.activeFlowId === flowAt && entry.available() !== null
    return show(event, build, alive, (request, recheck) => {
      if (request.command === 'folder.open') {
        entry.expand?.()
        return
      }
      if (!SERVER_SET.has(request.command)) return
      // the Flow worktree commands open their windows with the node the menu saw (Download file runs at once).
      const scope = request.target as FileTarget
      if (scope.kind === 'folder' && request.command.startsWith('folder.')) {
        openAction({
          kind: request.command as Extract<MenuActionTarget, { root: boolean }>['kind'],
          projectId: scope.projectId, flowId: scope.flowId, path: scope.path, root: scope.root,
        }, recheck)
      } else if (scope.kind === 'file' && request.command.startsWith('file.')) {
        const node = { projectId: scope.projectId, flowId: scope.flowId, path: scope.path }
        openAction(request.command === 'file.git.changes'
          ? { kind: 'file.git.changes', ...node, compare: entry.compare?.() ?? null }
          : { kind: request.command as 'file.download' | 'file.delete', ...node }, recheck)
      }
    }, entry.fallback)
  }

  function fileChanges(
    target: { projectId: string; flowId: string; path: string; compare: MenuActionCompare }, alive: () => boolean,
  ): boolean {
    if (!deps.server) return false
    const flowAt = center.state.activeFlowId
    const valid = () => deps.projectId() === target.projectId && center.state.activeFlowId === flowAt && alive()
    if (!valid()) return false
    openAction({ kind: 'file.git.changes', projectId: target.projectId, flowId: target.flowId, path: target.path, compare: target.compare }, valid)
    return true
  }

  // ── ③ Flow tabs ───────────────────────────────────────────────────────────────────────────────

  const openTabIds = () => center.state.tabs.map((tab) => tab.flowId)

  function tab(event: MouseEvent, flowId: string | null, fallback?: HTMLElement | null): boolean {
    const target = { kind: 'tab' as const, flowId, tabIds: openTabIds() }
    const projectAt = deps.projectId()
    const build = () => flowTabMenu({ target, available: { openTabIds: openTabIds() }, connected })
    const alive = () => deps.projectId() === projectAt && (flowId === null || openTabIds().includes(flowId))
    return show(event, build, alive, (request) => {
      // The tab ids of this moment, each closed through the session's one close (its pending saves included).
      const ids = openTabIds()
      const close = request.command === 'tab.close'
        ? ids.filter((id) => id === flowId)
        : request.command === 'tab.closeOthers'
          ? ids.filter((id) => id !== flowId)
          : request.command === 'tab.closeAll' ? ids : []
      for (const id of close) center.closeFlow(id)
    }, fallback)
  }

  // ── ④ Canvas ──────────────────────────────────────────────────────────────────────────────────

  /** The shown Canvas of the Flow, or null (not the active Flow, Graph not ready). */
  function canvasState(flowId: string) {
    if (center.state.activeFlowId !== flowId) return null
    const load = center.state.graphs[flowId]
    const view = center.state.views[flowId]
    if (load?.status !== 'ready' || !view) return null
    const graph = load.graph as FlowGraph
    const marks = center.runMarks(flowId)
    return { graph, marks, view, editable: graph.draft?.editable === true && marks.lock === null }
  }

  const selectionKey = (flowId: string) => {
    const view = center.state.views[flowId]
    return JSON.stringify([view?.selectedNodeIds ?? null, center.selectMode.value])
  }

  function cardDefinitions(): PaletteItemDefinition[] {
    // the join card and, on the main Canvas, the subflow card follow the default items.
    return [
      ...DEFAULT_PALETTE_ITEMS.map((item) => paletteItemDefinition(item, t(`gui.designer.palette.items.${item.labelKey}`))),
      paletteItemDefinition(JOIN_PALETTE_ITEM, t(JOIN_CARD_LABEL_KEY)),
      ...(center.activeSubflow?.value ? [] : [paletteItemDefinition(SUBFLOW_PALETTE_ITEM, t(SUBFLOW_CARD_LABEL_KEY))]),
    ]
  }

  /** The Edit menu's alignment / layout of now: its groups, its words (gui.designer.top.arrange.*) and its rule. */
  function arrangeChoices(): ArrangeChoice[][] {
    return deps.arrange.groups.map((group) => group.map((command) => ({
      command,
      label: t(`gui.designer.top.arrange.${command.slice('edit.'.length)}`),
      disabled: !deps.arrange.enabled(command),
    })))
  }

  /** The card's existing run menu worded as FlowCanvas worded it. */
  function runItems(flowId: string, nodeId: string): CardRunItem[] {
    return center.cardMenu(flowId, nodeId).flatMap((entry: FlowCardMenuItem) => {
      if (entry.key === 'delete') return []
      const label = t(`gui.designer.center.card_menu.${entry.key}`)
      const reasonKey = entry.reasonKey ?? (entry.reason ? `gui.designer.center.card_menu.reasons.${entry.reason}` : '')
      // a reason that never passes stands under the label; one that only waits stays in it.
      if (entry.reason === 'already_published') return [{ command: RUN_COMMANDS[entry.key], label, hint: t(reasonKey), disabled: entry.disabled, danger: entry.danger }]
      return [{
        command: RUN_COMMANDS[entry.key],
        label: reasonKey && te(reasonKey) ? t('gui.designer.center.card_menu.with_reason', { label, reason: t(reasonKey) }) : label,
        disabled: entry.disabled,
        danger: entry.danger,
      }]
    })
  }

  const CANVAS_CONNECTED: readonly MenuItemCommand[] = Object.freeze([...connected, ...Object.values(RUN_COMMANDS), 'edge.continueLine' as const, ...SUBFLOW_COMMANDS])

  /** The Canvas menu of the entry from the state of now (the card kind from the selection of now). */
  function buildCanvas(entry: CanvasMenuEntry, screen: Point): MenuModel | null {
    const state = canvasState(entry.flowId)
    if (!state) return null
    const { graph, marks, view, editable } = state
    let target: CanvasTarget
    if (entry.kind === 'canvas') {
      if (!entry.canvas) return null
      target = { kind: 'canvas', flowId: entry.flowId, screen, canvas: entry.canvas }
      return canvasMenu({
        target,
        available: { editable, hasSaveTarget: editable, canSelectAll: deps.canSelectAll(), graphReady: true, canPaste: center.canPaste(entry.flowId) },
        connected: CANVAS_CONNECTED,
        definitions: cardDefinitions(),
        arrange: arrangeChoices(),
      })
    }
    if (entry.kind === 'node') {
      const node = entry.nodeId ? graph.nodes.find((candidate) => candidate.id === entry.nodeId) : undefined
      if (!node) return null
      target = canvasNodeTarget(entry.flowId, node.id, entry.alone ? [] : view.selectedNodeIds)
      // A subflow, its start and its end take none of a work card's commands; the subflow has its own two.
      if (target.kind === 'node' && center.isSubflowCard(entry.flowId, node.id)) {
        const subflow = center.subflowMenu(entry.flowId, node.id)
        return subflow && canvasMenu({ target, available: { editable, subflow }, connected: CANVAS_CONNECTED })
      }
      const leaving = target.kind === 'multi' ? target.selectedNodeIds : [node.id]
      const discardedDelete = center.cardDiscarded(entry.flowId, node.id)
        ? center.cardMenu(entry.flowId, node.id).find((item: FlowCardMenuItem) => item.key === 'delete') : undefined
      // A card of a multi-selection takes no single card command, its run menu included (§3.6); its menu is the
      // multi-selection's (alignment runs on the selection, the rest unimplemented).
      return canvasMenu({
        target,
        available: {
          editable,
          structureEditable: node.structureEditable === true && !marks.protectedNodeIds.has(node.id),
          definitionExists: !!node.definition,
          orphanDeletable: center.orphanDeletable(entry.flowId, node.id),
          discardedDelete: discardedDelete && { disabled: discardedDelete.disabled, linksFirst: discardedDelete.reason === 'links_first' },
          hasCardId: cardCopyId(node.cardRef, node.document?.docId) !== null,
          writable: !center.isFlowReadOnly(entry.flowId),
          ...(graph.subflow ? { takeOut: center.canMoveCards(entry.flowId, leaving, null) } : {}),
        },
        connected: CANVAS_CONNECTED,
        runItems: target.kind === 'node' ? runItems(entry.flowId, node.id) : [],
        arrange: target.kind === 'multi' ? arrangeChoices() : [],
      })
    }
    const edge = entry.edgeId ? graph.edges.find((candidate) => candidate.id === entry.edgeId) : undefined
    // A reference line is never drawn, so it is never a target.
    if (!edge || edge.edgeClass === 'reference') return null
    target = { kind: 'edge', flowId: entry.flowId, edgeId: edge.id }
    // a branch arrow's "continue the original line", judged from the graph of now.
    const choice = continueLineChoice(graph, edge.id)
    return canvasMenu({
      target,
      available: {
        editable: editable && edge.editable === true,
        progressed: isEdgeProgressed(graph, edge.id) || isEdgeProtected({ edgeClass: edge.edgeClass ?? null, target: edge.target }, marks.protectedNodeIds),
        continueLine: choice ? (choice.unsaved ? 'unsaved' : choice.current ? 'current' : 'available') : null,
        lineEditable: marks.lock === null && !center.isFlowReadOnly(entry.flowId)
          && !(choice && continueLineMovesStarted(graph, choice, marks.protectedNodeIds)),
      },
      connected: CANVAS_CONNECTED,
    })
  }

  function canvas(event: MouseEvent, entry: CanvasMenuEntry): boolean {
    const screen = { x: event.clientX, y: event.clientY }
    const projectAt = deps.projectId()
    const selectionAt = selectionKey(entry.flowId)
    const build = () => buildCanvas(entry, screen)
    // The card kind follows selectedNodeIds, so a selection or select mode change closes the menu (§3.4).
    const alive = () => deps.projectId() === projectAt && selectionKey(entry.flowId) === selectionAt && buildCanvas(entry, screen) !== null
    // The card's kind switch is read while its menu is open (not for a card of a multi-selection).
    const kindCard = kindCardOf(entry)
    if (kindCard) center.watchCardKind(kindCard)
    const opened = show(event, build, alive, (request) => {
      const scope = request.target as CanvasTarget
      if (!canvasState(scope.flowId)) return
      if (request.command === 'canvas.addCard' && scope.kind === 'canvas' && request.definition) {
        // The Palette drop path, with the definition the submenu chose, at the point right-clicked.
        const definition = JSON.stringify(request.definition)
        const transfer = { getData: (type: string) => (type === PALETTE_DRAG_MIME ? definition : '') }
        center.dropOnCanvas(scope.flowId, transfer, scope.canvas.x, scope.canvas.y)
      } else if ((request.command === 'canvas.arrange' && scope.kind === 'canvas') || (request.command === 'multi.arrange' && scope.kind === 'multi')) {
        // The Edit menu's alignment / layout on the active Flow's selection — the one seen at open (alive checked it).
        if (request.arrange) deps.arrange.run(scope.flowId, request.arrange)
      } else if (request.command === 'canvas.selectAll') {
        deps.selectAll(scope.flowId)
      } else if (request.command === 'node.delete' && scope.kind === 'node') {
        // an orphan empty document card deletes its document (not a draft edit); the other cards as before.
        if (center.orphanDeletable(scope.flowId, scope.nodeId)) void center.deleteOrphanDocument(scope.flowId, scope.nodeId)
        else center.removeNode(scope.flowId, scope.nodeId)
      } else if (request.command === 'subflow.remove' && scope.kind === 'node') {
        center.removeNode(scope.flowId, scope.nodeId)
      } else if (request.command === 'subflow.rename' && scope.kind === 'node') {
        center.askSubflowRename(scope.flowId, scope.nodeId)
      } else if (request.command === 'node.takeOut' && scope.kind === 'node') {
        center.moveCards(scope.flowId, [scope.nodeId], null)
      } else if (request.command === 'edge.disconnect' && scope.kind === 'edge') {
        center.removeEdge(scope.flowId, scope.edgeId)
      } else if (request.command === 'edge.continueLine' && scope.kind === 'edge') {
        void center.continueLine(scope.flowId, scope.edgeId)
      } else if (request.command === 'node.copyId' && scope.kind === 'node') {
        // the id the Inspector's Copy ID copies, read from the current graph —
        // the card's full display id, its document id only while it has no number.
        const copied = canvasState(scope.flowId)?.graph.nodes.find((candidate) => candidate.id === scope.nodeId)
        const id = copied ? cardCopyId(copied.cardRef, copied.document?.docId) : null
        if (id) deps.copyDocumentId?.(id)
      } else if (request.command in RUN_KEYS && scope.kind === 'node') {
        center.chooseCardMenu(scope.flowId, scope.nodeId, RUN_KEYS[request.command as CardRunCommand])
      } else if (request.command === 'node.detail' && scope.kind === 'node') {
        // the card selected — the bottom Inspector shows the selected card.
        center.selectNode(scope.flowId, scope.nodeId)
      } else if (request.command === 'node.copy' && scope.kind === 'node') {
        center.copyNodes(scope.flowId, [scope.nodeId])
      } else if (request.command === 'canvas.paste' && scope.kind === 'canvas') {
        center.pasteNodes(scope.flowId)
      } else if (scope.kind === 'multi') {
        // the selection seen at open (alive checked it is still the one).
        const ids = scope.selectedNodeIds
        if (request.command === 'multi.copy') center.copyNodes(scope.flowId, ids)
        else if (request.command === 'multi.takeOut') center.moveCards(scope.flowId, ids, null)
        else if (request.command === 'multi.delete') center.removeNodes(scope.flowId, ids)
        else if (request.command === 'multi.editSettings') center.openMultiSettings(scope.flowId, ids)
        else if (request.command === 'multi.holdSet' || request.command === 'multi.holdRelease') void center.holdNodes(scope.flowId, ids, request.command === 'multi.holdSet')
        else if (request.command === 'multi.discard') center.askDiscardNodes(scope.flowId, ids)
      }
    }, entry.fallback)
    if (kindCard) {
      kindMenu.value = opened && open.value ? { ...kindCard, generation: open.value.generation } : null
      if (!kindMenu.value) center.watchCardKind(null)
    }
    return opened
  }

  /** The open menu of a single card, whose kind switch is watched; null while no such menu is open. */
  const kindMenu = shallowRef<{ readonly flowId: string; readonly nodeId: string; readonly generation: number } | null>(null)

  function kindCardOf(entry: CanvasMenuEntry): { flowId: string; nodeId: string } | null {
    const view = center.state.views[entry.flowId]
    if (entry.kind !== 'node' || !entry.nodeId || !view) return null
    return canvasNodeTarget(entry.flowId, entry.nodeId, entry.alone ? [] : view.selectedNodeIds).kind === 'node'
      ? { flowId: entry.flowId, nodeId: entry.nodeId } : null
  }

  const isKindSwitch = (item: FlowCardMenuItem) => item.key === 'switch_to_bug' || item.key === 'switch_to_requirement'
  // Its state is read (again) after the menu opened: the open menu shows what holds now.
  watch(
    () => {
      const menu = kindMenu.value
      return menu ? JSON.stringify([menu.generation, center.cardMenu(menu.flowId, menu.nodeId).filter(isKindSwitch)]) : null
    },
    () => {
      const entry = open.value
      const model = entry && entry.generation === kindMenu.value?.generation && !entry.used && entry.alive() ? entry.build() : null
      if (entry && model) host.update(model, entry.generation)
    },
  )
  // The menu closed or another one took its place: nothing is read for the card any more.
  watch(() => host.current.value?.generation ?? null, (generation) => {
    if (kindMenu.value === null || kindMenu.value.generation === generation) return
    kindMenu.value = null
    center.watchCardKind(null)
  })

  const subflow: DesignerContextMenuApi['subflow'] = (event, row, fallback) =>
    canvas(event, { flowId: row.flowId, kind: 'node', nodeId: row.nodeKey, alone: true, fallback })

  /** The Canvas root keeps the disposer and releases the guard when it unmounts. */
  function guardCanvas(element: HTMLElement): () => void {
    return attachRightButtonGuard(element)
  }

  // ── ⑤ Palette ─────────────────────────────────────────────────────────────────────────────────

  /** Placing needs the open Flow's Canvas to take a card (the Canvas click placement's own condition). */
  function canPlace(): boolean {
    const flowId = center.state.activeFlowId
    return flowId !== null && !!canvasState(flowId)?.editable
  }

  function palette(event: MouseEvent, entry: PaletteMenuEntry): boolean {
    const definition = { ...entry.definition }
    const target = { kind: 'palette' as const, definitionId: definition.itemId }
    const flowAt = center.state.activeFlowId
    const build = () => paletteMenu({ target, available: { canPlace: canPlace() }, connected })
    const alive = () => center.state.activeFlowId === flowAt && (entry.alive?.() ?? true)
    return show(event, build, alive, (request) => {
      if (request.command === 'palette.addCard' && center.state.activeFlowId !== null) deps.selectPalette(definition)
    }, entry.fallback)
  }

  // ── invalidation (§3.4) ───────────────────────────────────────────────────────────────────────

  // The target left (graph re-read, tab closed, tree refreshed, selection changed): close, run nothing.
  watch(
    () => {
      const generation = host.current.value?.generation
      const entry = open.value
      return entry && generation === entry.generation ? entry.alive() : true
    },
    (ok) => {
      if (!ok && open.value) host.invalidate(open.value.generation)
    },
  )
  // Another project or active Flow, or an area hidden.
  watch(() => [deps.projectId(), center.state.activeFlowId, deps.layout?.()], () => host.close())

  // Another project closes a 2-B window (its target belongs to the project it was opened in).
  watch(() => deps.projectId(), () => { pending.value = null })

  // the browser's own menu stays shut in the Designer (editable areas excepted), released with the Shell.
  let releaseNativeBlock: (() => void) | null = null
  onMounted(() => { releaseNativeBlock = attachNativeMenuBlock(document) })

  onBeforeUnmount(() => {
    releaseNativeBlock?.()
    releaseNativeBlock = null
    host.close()
    pending.value = null
  })

  const api: DesignerContextMenuApi = { project, file, fileChanges, tab, canvas, subflow, guardCanvas, palette }
  provide(DESIGNER_CONTEXT_MENU, api)
  /** the 2-B windows the Shell mounts (`<component:is="dialogs":actions="actions" />`) and their state. */
  const actions: DesignerMenuActionsHandle | null = deps.server ? {
    pending,
    server: deps.server,
    close: (seq) => {
      if (pending.value?.seq === seq) pending.value = null
    },
  } : null
  return { host, run, api, actions, dialogs: markRaw(DesignerMenuActions) }
}

