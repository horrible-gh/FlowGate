// Designer top band model: the commands the Header,
// Menu Bar and Toolbar emit, the Menu Bar structure, the search scopes, the layout density
// levels, the Window menu targets and the UI-only run state. Pure data and functions: no
// screen, store, API or persistence.
//
// The parts only emit commands. The DesignerShell handles the ones whose target already exists
// (left / right panel display, panel tabs, run button state, density choice); every other
// command is the event boundary a later Feature group wires (0001-R §8). No keyboard shortcut is
// assigned or shown here — shortcuts are decided in a later step (0001-R §6.7, 0007-T §7).
//
// (CH contract D): alignment / layout is a submenu of the Edit menu and the Toolbar's
// alignment / layout ▾ drop-down, both listing the same commands — six alignment and two equal distribution of the selected cards
// (2 / 3 or more selected, `selectedCount`) and, in the Toolbar's, auto-layout.
//
// the density is the step a card drag moves in (DENSITY_MOVE_STEP, the one place
// its numbers live); freeform forces none. It never lays cards out and never starts or stops auto-layout.
//
// (R §run control, the discussion): the run commands follow the open Flow's run phase —
// idle: Next Step · Run All; running: Pause · Stop; paused: Resume · Stop; stopping: Retry stop (0156 D8: the server's repeated Stop goes on with the stop).
// No standing button is added (the Toolbar shows the two of the phase in place). The Run menu's Run next step · All
// Run · Stop run · Flow verification follow the same rule and Rerun is never available (Q7: no reset / forced rerun in a
// Graph Flow). While one run command is answered (`runBusy`) every run command waits.
// so does every run command while the open Flow's run status is not confirmed (`runUnknown`) — a run being
// read, or whose read failed, is not idle.

/** Commands of the top band. Window panel / tab and density choices have their own events. */
export type DesignerTopCommand =
  | 'project.new'
  | 'project.open'
  | 'project.close'
  | 'group.new'
  | 'group.open'
  | 'group.close'
  | 'flow.new'
  | 'flow.open'
  | 'flow.close'
  /** F160-3: File › Preferences… — opens the Preferences window (always available). */
  | 'designer.preferences'
  | 'designer.close'
  | 'edit.undo'
  | 'edit.redo'
  | 'edit.cut'
  | 'edit.copy'
  | 'edit.paste'
  | 'edit.delete'
  /** alignment / equal distribution of the selected cards (DESIGNER_ARRANGE_GROUPS). */
  | DesignerArrangeCommand
  /** horizontal / Vertical auto-layout (DESIGNER_AUTO_LAYOUT_COMMANDS). */
  | DesignerAutoLayoutCommand
  | 'edit.select-all'
  /** the Toolbar's [선택] toggle (area / click multi-selection on the Canvas). */
  | 'edit.select-mode'
  | 'run.next'
  | 'run.all'
  /** Pause (running -> paused) and Resume (paused -> running), Toolbar only. */
  | 'run.pause'
  | 'run.resume'
  | 'run.stop'
  | 'run.rerun'
  | 'run.validate'
  | 'view.attachments'
  /** 0078: the toolbar's [터미널] (admins only) — opens the open Flow's terminal window. */
  | 'view.terminal'
  /** F163-5: the toolbar's / taskbar's [파일] (anyone, while a Flow is open) — opens the File tool (rightDockTools `openFile`). */
  | 'view.files'
  | 'view.fit'
  | 'view.zoom-in'
  | 'view.zoom-out'
  | 'view.zoom-reset'
  /**
   * Window › Reset Window Layout — Dock sizes, both Docks shown, the first tab of each; F163-5: also the right tools'
   * order and places, every closed tab on again, the File tool closed.
   */
  | 'window.reset-layout'
  | 'help.shortcuts'
  | 'help.guide'
  | 'help.about'
  | 'header.notifications'
  | 'header.settings'
  | 'header.user'

/** the alignment / distribution commands (the Center's arrange kinds after `edit.`). */
export type DesignerArrangeCommand =
  | 'edit.align-left'
  | 'edit.align-center'
  | 'edit.align-right'
  | 'edit.align-top'
  | 'edit.align-middle'
  | 'edit.align-bottom'
  | 'edit.distribute-horizontal'
  | 'edit.distribute-vertical'

/** The alignment / layout submenu in display order, one group per separator: horizontal, vertical, equal distribution. */
export const DESIGNER_ARRANGE_GROUPS: readonly (readonly DesignerArrangeCommand[])[] = [
  ['edit.align-left', 'edit.align-center', 'edit.align-right'],
  ['edit.align-top', 'edit.align-middle', 'edit.align-bottom'],
  ['edit.distribute-horizontal', 'edit.distribute-vertical'],
]

/**
 * auto-layout by direction — the former single auto-layout is these two, after the
 * alignment / distribution groups in the Toolbar's alignment / layout ▾ and in the Edit menu. The direction is the command's only: no last
 * direction is kept or shown.
 */
export type DesignerAutoLayoutCommand = 'edit.auto-layout-horizontal' | 'edit.auto-layout-vertical'

export const DESIGNER_AUTO_LAYOUT_COMMANDS: readonly DesignerAutoLayoutCommand[] = ['edit.auto-layout-horizontal', 'edit.auto-layout-vertical']

/** Shared order for Edit > Arrange and the Toolbar dropdown. */
export const DESIGNER_LAYOUT_GROUPS: readonly (readonly DesignerTopCommand[])[] = [...DESIGNER_ARRANGE_GROUPS, DESIGNER_AUTO_LAYOUT_COMMANDS]

/** The direction a auto-layout command lays the Flow out in, or null for any other command. */
export function autoLayoutDirectionOf(cmd: DesignerTopCommand): 'horizontal' | 'vertical' | null {
  if (cmd === 'edit.auto-layout-horizontal') return 'horizontal'
  return cmd === 'edit.auto-layout-vertical' ? 'vertical' : null
}

/** How many selected cards a alignment (2) / equal distribution (3) command needs. */
export function arrangeSelectionMinimum(cmd: DesignerTopCommand): number | null {
  if (cmd === 'edit.distribute-horizontal' || cmd === 'edit.distribute-vertical') return 3
  return cmd.startsWith('edit.align-') ? 2 : null
}

/** File menu levels that carry a "recent" submenu. */
export type DesignerRecentKind = 'project' | 'group' | 'flow'

/** One entry of a recent submenu. The lists are fed from outside; nothing is read here. */
export interface DesignerRecentItem {
  id: string
  name: string
}

export type DesignerRecentLists = Readonly<Record<DesignerRecentKind, readonly DesignerRecentItem[]>>

export const EMPTY_RECENT_LISTS: DesignerRecentLists = Object.freeze({ project: [], group: [], flow: [] })

export interface DesignerRecentRequest {
  kind: DesignerRecentKind
  id: string
}

/**
 * Canvas layout density, widest first: wide / normal / narrow / freeform. the earlier change the earlier implementation
 * (rejection: the terms are wide, normal, narrow): the three stepped densities were renamed — the steps stay 40 / 20 / 10.
 */
export type DesignerDensity = 'wide' | 'normal' | 'narrow' | 'free'

export const DESIGNER_DENSITIES: readonly DesignerDensity[] = ['wide', 'normal', 'narrow', 'free']

/**
 * the step, in Canvas (Graph) units, a card drag moves in at each density — widest
 * first, coarse to fine. 0018-TR rework: the step is a lattice — the dragged card lands on the nearest Graph
 * point whose x and y are whole steps, the other dragged cards keep their offset to it (canvasView.ts
 * stepGroupMove), so a dragged selection keeps its relative layout — and the Canvas dot grid draws exactly that
 * lattice (canvasView.ts canvasDotGrid), so a density shows its own dot spacing. freeform (`null`) forces no step
 * and shows no grid: a card stays exactly where it is dropped. Choosing a density moves nothing by itself.
 *
 * Unit: the server's auto placement (auto_layout.py) puts every card on a 20 lattice — its column step 260,
 * stack step 140, row offsets 180 / 320 / 200 and collision step 120 are all multiples of 20 — so a placed card is
 * on the 20 and 10 lattices (40: every second one). Vue Flow's own snap (`snapToGrid`) stays off: it rounds every
 * dragged card to the grid by itself and would break a group's layout.
 */
export const DENSITY_MOVE_STEP: Readonly<Record<DesignerDensity, number | null>> = Object.freeze({
  wide: 40,
  normal: 20,
  narrow: 10,
  free: null,
})

/**
 * F160-4: the density a person chose to start in (the server's `designer_start_density`: wide / normal / narrow /
 * freeform) as the Designer's density. `freeform` is the server's name for `free`; anything else unknown is `normal`.
 */
export function densityFromStart(value: string): DesignerDensity {
  if (value === 'freeform') return 'free'
  return DESIGNER_DENSITIES.find((density) => density === value) ?? 'normal'
}

/** Independent display areas: shown / hidden, drawn as check items (0001-R §3.5). */
export type DesignerWindowPanel = 'left' | 'right' | 'inspector' | 'minimap'

export const DESIGNER_WINDOW_PANELS: readonly DesignerWindowPanel[] = ['left', 'right', 'inspector', 'minimap']

/** Tabs inside the left / right panels: move targets, one active per panel (0001-R §3.5). */
export type DesignerWindowTab = 'project' | 'file' | 'palette' | 'conversation' | 'git'

/** Window menu tab groups, one per panel, in display order. */
export const DESIGNER_WINDOW_TAB_GROUPS: readonly (readonly DesignerWindowTab[])[] = [
  ['project'],
  ['palette', 'conversation', 'git'],
]

/** What the Window menu shows: each panel's visibility and the active tab of each panel. */
export interface DesignerWindowState {
  panels: Readonly<Record<DesignerWindowPanel, boolean>>
  activeTabs: readonly DesignerWindowTab[]
  /** F160-4: the tabs the person turned off in the Preferences window (their Window menu rows are unavailable). */
  hiddenTabs?: readonly DesignerWindowTab[]
}

/** Global search scopes (0001-R §2.2). */
export type DesignerSearchScope = 'all' | 'flow' | 'node' | 'file' | 'document'

export const DESIGNER_SEARCH_SCOPES: readonly DesignerSearchScope[] = ['all', 'flow', 'node', 'file', 'document']

/**
 * Clickable search examples. i18n `search.examples.<key>` is the label, `search.example_values.<key>`
 * the text the click puts into the input.
 */
export const DESIGNER_SEARCH_EXAMPLES: readonly string[] = ['designer', 'document_id', 'file_name', 'flow_name']

export interface DesignerSearchRequest {
  scope: DesignerSearchScope
  query: string
}

/** Locales of the shared i18n instance, in the order the Header shows them. */
export type DesignerLocale = 'ko' | 'en' | 'ja'

export const DESIGNER_LOCALES: readonly DesignerLocale[] = ['ko', 'en', 'ja']

// --- Menu Bar structure ------------------------------------------------------------------------

export type DesignerMenuKey = 'file' | 'edit' | 'run' | 'view' | 'window' | 'help'

/** One row of a menu. `label` is an i18n key under `gui.designer.top.items`. */
export type DesignerMenuEntry =
  | { kind: 'command'; command: DesignerTopCommand; label: string }
  | { kind: 'recent'; recent: DesignerRecentKind; label: string }
  | { kind: 'density'; label: string }
  /** the alignment / layout submenu (DESIGNER_ARRANGE_GROUPS). */
  | { kind: 'arrange'; label: string }
  | { kind: 'panel'; panel: DesignerWindowPanel }
  | { kind: 'tab'; tab: DesignerWindowTab }
  | { kind: 'separator' }

export interface DesignerMenu {
  key: DesignerMenuKey
  entries: readonly DesignerMenuEntry[]
}

const item = (cmd: DesignerTopCommand, label: string): DesignerMenuEntry => ({ kind: 'command', command: cmd, label })
const separator: DesignerMenuEntry = { kind: 'separator' }

/** The six menus in display order. No AI menu, no Save / Save As (0001-R §3 / §3.1). */
export const DESIGNER_MENUS: readonly DesignerMenu[] = [
  {
    key: 'file',
    entries: [
      item('project.new', 'project_new'),
      item('project.open', 'project_open'),
      { kind: 'recent', recent: 'project', label: 'project_recent' },
      item('project.close', 'project_close'),
      separator,
      item('group.new', 'group_new'),
      item('group.open', 'group_open'),
      { kind: 'recent', recent: 'group', label: 'group_recent' },
      item('group.close', 'group_close'),
      separator,
      item('flow.new', 'flow_new'),
      item('flow.open', 'flow_open'),
      { kind: 'recent', recent: 'flow', label: 'flow_recent' },
      item('flow.close', 'flow_close'),
      separator,
      item('designer.preferences', 'designer_preferences'),
      item('designer.close', 'designer_close'),
    ],
  },
  {
    key: 'edit',
    entries: [
      item('edit.undo', 'undo'),
      item('edit.redo', 'redo'),
      separator,
      item('edit.cut', 'cut'),
      item('edit.copy', 'copy'),
      item('edit.paste', 'paste'),
      item('edit.delete', 'delete'),
      separator,
      { kind: 'arrange', label: 'arrange' },
      separator,
      item('edit.select-all', 'select_all'),
    ],
  },
  {
    key: 'run',
    entries: [
      item('run.next', 'run_next'),
      item('run.all', 'run_all'),
      separator,
      item('run.stop', 'run_stop'),
      item('run.rerun', 'run_rerun'),
      separator,
      item('run.validate', 'run_validate'),
    ],
  },
  {
    key: 'view',
    entries: [
      item('view.fit', 'zoom_fit'),
      item('view.zoom-in', 'zoom_in'),
      item('view.zoom-out', 'zoom_out'),
      item('view.zoom-reset', 'zoom_reset'),
      separator,
      { kind: 'density', label: 'density' },
    ],
  },
  {
    key: 'window',
    entries: [
      ...DESIGNER_WINDOW_PANELS.map((panel): DesignerMenuEntry => ({ kind: 'panel', panel })),
      ...DESIGNER_WINDOW_TAB_GROUPS.flatMap((group): DesignerMenuEntry[] => [
        separator,
        ...group.map((tab): DesignerMenuEntry => ({ kind: 'tab', tab })),
      ]),
      separator,
      item('window.reset-layout', 'window_reset_layout'),
    ],
  },
  {
    key: 'help',
    entries: [item('help.shortcuts', 'shortcuts'), item('help.guide', 'guide'), separator, item('help.about', 'about')],
  },
]

// --- run state ---------------------------------------------------------------------------------

/**
 * the open Flow's run phase the run commands follow — the server's run status
 * (`running` | `paused` | `stopping`; anything else, or no run, is `idle`).
 */
export type DesignerRunPhase = 'idle' | 'running' | 'paused' | 'stopping'

export const DESIGNER_RUN_PHASES: readonly DesignerRunPhase[] = ['idle', 'running', 'paused', 'stopping']

/** The run phase of a server run status (an unknown status or no run is `idle`). */
export function runPhaseOf(status: string | null | undefined): DesignerRunPhase {
  return DESIGNER_RUN_PHASES.find((phase) => phase === status) ?? 'idle'
}

/** what the run commands' hold reads of the open Flow's run (FlowRunInfo fits). */
export interface DesignerRunHoldFacts {
  readonly status: string
  /** The server's `qa_responding`: an automatic Q&A responder answers a question of this run's card now (absent: not told). */
  readonly qaResponding?: boolean
}

/**
 * (NR the earlier change; F57-3, 0057 0001-R 4.3.2 Q-6) — while an AI holds a card's question (the server's
 * `qa_responding`: its responder answers, or it waits for a responder to start) the card goes on by itself once
 * answered, and the server refuses to go on (`resume_run`, 409 `qa_responding`) for an idle or a paused run: those
 * commands wait (`DesignerMenuTargets.runHold`) — Next Step / Run All on an idle run, Resume on a paused one. Only on the
 * server's word (`qaResponding === true`): an idle reason, a card's question mark or an older server (absent) never
 * holds, so a person's wait stays open; a responder that ended, failed or handed its question to a person is told false
 * by the next run read, which releases it at once. A running run is not held: its phase offers Pause / Stop only, and
 * both stay available while an AI answers (Q-7). An idle run an AI answers for shows the running run's buttons
 * (`runButtonPhase`), so its Next Step / Run All are not offered at all there.
 */
export function runCommandHold(run: DesignerRunHoldFacts | null | undefined): boolean {
  return run?.qaResponding === true && (run.status === 'idle' || run.status === 'paused')
}

/**
 * F57-3 (0057 0001-R 4.3.2, Q-5 / Q-7) — the phase the run buttons and the Run menu follow for a server run: the run's
 * own (`runPhaseOf`), except an idle run whose card's question an AI holds now (the server's `qa_responding`): it reads
 * "Running · Q Answering" on the band and offers what a running run offers — Pause / Stop, which the server takes for
 * such an idle run too (`pause_run` idle -> paused, `stop_run` stops the answering AI and hands the question to a
 * person). Next Step / Run All are then not offered (Q-6, the server refuses them: 409 `qa_responding`). Only on the
 * server's word: an older server (absent) or a person's wait (false) keeps the idle buttons.
 */
export function runButtonPhase(run: DesignerRunHoldFacts | null | undefined): DesignerRunPhase {
  const phase = runPhaseOf(run?.status)
  return phase === 'idle' && run?.qaResponding === true ? 'running' : phase
}

/** the run commands an AI's question hold keeps waiting — the ones that go on (Flow verification starts nothing; Pause / Stop never wait). */
const HELD_RUN_COMMANDS: ReadonlySet<DesignerTopCommand> = new Set<DesignerTopCommand>(['run.next', 'run.all', 'run.resume'])

/**
 * Screen state of the top band, owned by one DesignerShell like its layout. The current density is never persisted (the
 * View menu changes this screen only); a Designer starts at the density the person chose in the Preferences window
 * (F160-4, `designer_start_density`, normal until chosen) — the Shell passes it in as `density`.
 */
export interface DesignerTopState {
  runPhase: DesignerRunPhase
  density: DesignerDensity
}

export function createDesignerTopState(density: DesignerDensity = 'normal'): DesignerTopState {
  return { runPhase: 'idle', density }
}

/**
 * Run phase after a command where no server run stands behind the buttons (a sample source): a command runs,
 * Pause pauses, Resume runs again and Stop ends it at once. A server Flow's phase is its run's (`runPhaseOf`).
 */
export function nextRunPhase(current: DesignerRunPhase, cmd: DesignerTopCommand): DesignerRunPhase {
  if (!isRunCommandEnabled(cmd, current)) return current
  if (cmd === 'run.next' || cmd === 'run.all' || cmd === 'run.resume') return 'running'
  if (cmd === 'run.pause') return 'paused'
  if (cmd === 'run.stop') return 'idle'
  return current
}

/** Whether a run command fits the run phase (R: the buttons of each phase); other commands are not run commands. */
function isRunCommandEnabled(cmd: DesignerTopCommand, phase: DesignerRunPhase): boolean {
  if (cmd === 'run.next' || cmd === 'run.all' || cmd === 'run.validate') return phase === 'idle'
  if (cmd === 'run.pause') return phase === 'running'
  if (cmd === 'run.resume') return phase === 'paused'
  if (cmd === 'run.stop') return phase === 'running' || phase === 'paused' || phase === 'stopping' // 0156 T4 D8: re-stop
  return false // run.rerun: Q7, no reset / forced rerun in a Graph Flow
}

/**
 * the run band beside the run buttons (the place of 0056's "Stopped · Next card: N waiting"): the
 * run's status, its command, why an idle run is idle, its running / requested AI executions against the Flow's limit,
 * and the approved cards whose successors wait for the next command.
 */
export interface DesignerRunBand {
  readonly phase: DesignerRunPhase
  /** `step` | `full` (open key) on a running / paused run, else null. */
  readonly command: string | null
  /** Why an idle run is idle (open key), or null. */
  readonly idleReason: string | null
  readonly running: number
  readonly requested: number
  /** The Flow's execution limit, or null when not known. */
  readonly limit: number | null
  /** Approved cards whose successors wait for the next command, and their node keys (the tooltip). */
  readonly pendingCount: number
  readonly pendingNodeKeys: readonly string[]
  /**
   * F57-3 (0057 0001-R 4.3.2, Q-5): an AI holds a card's question of this run now (the server's `qa_responding`) — the
   * band reads "실행 중 · Q 답변 중", an idle run whose card's question an AI holds included. False when not told and
   * on a stopping run (its stop stops the answering AI too, Q-7).
   */
  readonly qaResponding: boolean
  /** the cards whose question an AI holds as the run read names them (`qa_responders[].label`), for the tooltip. */
  readonly qaLabels: readonly string[]
}

/** one Q-answer AI of the run read (`qa_responders[]`) as the band names it. */
export interface DesignerQaResponderLabel {
  readonly label: string
}

export interface DesignerRunFacts {
  readonly status: string
  readonly mode?: string | null
  readonly idleReason?: string | null
  readonly runningExecutionCount?: number
  readonly requestedExecutionCount?: number
  readonly executionLimit?: number | null
  readonly pendingPropagationCount?: number
  readonly pendingNodeKeys?: readonly string[]
  /** F57-3: the server's `qa_responding` (absent: not told). */
  readonly qaResponding?: boolean
  /** F57-3: the run read's `qa_responders` (absent: not told). */
  readonly qaResponders?: readonly DesignerQaResponderLabel[]
}

/** The band of a Flow's run, or null with no run (nothing ran yet). */
export function runBandView(run: DesignerRunFacts | null | undefined): DesignerRunBand | null {
  if (!run) return null
  const phase = runPhaseOf(run.status)
  const qaResponding = run.qaResponding === true && phase !== 'stopping'
  return {
    phase,
    command: phase === 'running' || phase === 'paused' ? run.mode ?? null : null,
    idleReason: phase === 'idle' ? run.idleReason ?? null : null,
    running: run.runningExecutionCount ?? 0,
    requested: run.requestedExecutionCount ?? 0,
    limit: run.executionLimit ?? null,
    pendingCount: Math.max(0, run.pendingPropagationCount ?? 0),
    pendingNodeKeys: [...(run.pendingNodeKeys ?? [])],
    qaResponding,
    qaLabels: qaResponding ? [...new Set((run.qaResponders ?? []).map((responder) => responder.label).filter(Boolean))] : [],
  }
}

/**
 * the band's colour, by the server's run status and idle reason only: a running run (its AI
 * executions are counted beside it) is `info`; an idle run waiting for a person (Human writing·Waiting for approval, Intervention required, Hold) or a paused
 * run is `warning`; one stopped by an error, a rejection or a merge conflict is `danger`; a completed run is
 * `success`; anything else (Next step completed, No cards to run, Stopped, an unknown reason) is `neutral`.
 */
export type DesignerRunBandTone = 'info' | 'warning' | 'danger' | 'success' | 'neutral'

const IDLE_REASON_TONES: Readonly<Record<string, DesignerRunBandTone>> = {
  completed: 'success',
  waiting_approval: 'warning',
  needs_intervention: 'warning',     // (waiting_confirm stays neutral, like a gate's confirm wait)
  hold: 'warning',
  error: 'danger',
  blocked_rejected: 'danger',
  merge_conflict: 'danger',
}

export function runBandTone(band: Pick<DesignerRunBand, 'phase' | 'idleReason'> & Partial<Pick<DesignerRunBand, 'qaResponding'>>): DesignerRunBandTone {
  // F57-3 (Q-5): an AI answering a card's question is the run working — the running colour, whatever the server's status.
  if (band.phase === 'running' || (band.qaResponding === true && band.phase !== 'stopping')) return 'info'
  if (band.phase === 'paused') return 'warning'
  if (band.phase === 'idle') return IDLE_REASON_TONES[band.idleReason ?? ''] ?? 'neutral'
  return 'neutral'
}

// --- menu targets (v02.0042 / v02.0043) ---------------------------------

/**
 * What the Designer holds for the menus to act on. `flow` is the work target of 0042 — an open
 * Flow — behind the Edit / Run / View commands, the layout density and Flow Close. `project` is
 * the Project context (the Project opened with Open, 0040) behind the Group / Flow commands,
 * their recent lists and Project Close. `group` is a Group row chosen in the Project Explorer,
 * behind Group Close. The File menu follows each command's own precondition (0043 0001-R §3),
 * not the work target alone: without it a first Flow could never be opened from the menu.
 */
export interface DesignerMenuTargets {
  project: boolean
  group: boolean
  flow: boolean
  readOnly?: boolean
  /**
   * whether the open Flow's structure edits can be undone / redone. Left out
   * (undefined) the command follows the open Flow alone; the Shell states both explicitly.
   */
  canUndo?: boolean
  canRedo?: boolean
  /** how many cards of the open Flow are selected (alignment 2+, equal distribution 3+). */
  selectedCount?: number
  /** F154-7: copied cards can be pasted on the open Flow (left out: the command follows the open Flow alone). */
  canPaste?: boolean
  /** a run command of the open Flow is being answered (every run command waits). */
  runBusy?: boolean
  /** A Stop request is awaiting its response; show progress immediately. */
  runStopping?: boolean
  /** A failed Stop request for this run can be sent again, never inferred from stopping alone. */
  runStopRetry?: boolean
  /** the open Flow's run status is not confirmed yet (every run command waits). */
  runUnknown?: boolean
  /** the server refused this person `project.run` here — every run command but Stop is off. */
  runRefused?: boolean
  /** an AI holds a card's question of the open Flow's idle or paused run (`runCommandHold`): Next Step / Run All / Resume wait. */
  runHold?: boolean
}

export const ALL_MENU_TARGETS: DesignerMenuTargets = Object.freeze({ project: true, group: true, flow: true })

export const NO_MENU_TARGETS: DesignerMenuTargets = Object.freeze({ project: false, group: false, flow: false })

/**
 * Commands that never wait for a target (0039 confirmed design 15-designer-shell-initial-state-v7):
 * creating / opening a Project, the Preferences window (F160-3), closing the Designer, Help and the Header entries. The Window
 * menu stays available as a whole, its one command (Reset Window Layout) included.
 */
const ALWAYS_COMMANDS: ReadonlySet<DesignerTopCommand> = new Set<DesignerTopCommand>([
  'project.new',
  'project.open',
  'designer.preferences',
  'designer.close',
  'window.reset-layout',
  'help.shortcuts',
  'help.guide',
  'help.about',
  'header.notifications',
  'header.settings',
  'header.user',
])

/** Commands that need the Project context only. */
const PROJECT_COMMANDS: ReadonlySet<DesignerTopCommand> = new Set<DesignerTopCommand>([
  'project.close',
  'group.new',
  'group.open',
  'flow.new',
  'flow.open',
])

/**
 * Whether a menu command can be chosen. ALWAYS_COMMANDS always can; PROJECT_COMMANDS need the
 * Project context, Group Close a chosen Group, Flow Close an open Flow; everything else needs the
 * open Flow and then the run phase decides (the run commands of each phase).
 */
export function isMenuCommandEnabled(
  cmd: DesignerTopCommand,
  runPhase: DesignerRunPhase,
  targets: DesignerMenuTargets = ALL_MENU_TARGETS,
): boolean {
  if (ALWAYS_COMMANDS.has(cmd)) return true
  if (PROJECT_COMMANDS.has(cmd)) return targets.project
  if (cmd === 'group.close') return targets.group
  if (cmd === 'flow.close') return targets.flow
  if (!targets.flow) return false
  if (targets.readOnly && (cmd.startsWith('run.') || (cmd.startsWith('edit.') && !['edit.select-all', 'edit.select-mode', 'edit.copy'].includes(cmd)))) return false
  if (cmd === 'edit.undo') return targets.canUndo !== false
  if (cmd === 'edit.redo') return targets.canRedo !== false
  // F154-7: Cut / Copy / Delete need a selected card, Paste copied cards of this Flow.
  if (cmd === 'edit.cut' || cmd === 'edit.copy' || cmd === 'edit.delete') return targets.selectedCount === undefined || targets.selectedCount > 0
  if (cmd === 'edit.paste') return targets.canPaste !== false
  const minimum = arrangeSelectionMinimum(cmd)
  if (minimum !== null) return (targets.selectedCount ?? 0) >= minimum
  if (cmd.startsWith('run.')) {
    if (targets.runRefused === true && cmd !== 'run.stop') return false
    if (cmd === 'run.stop' && runPhase === 'stopping' && targets.runStopRetry !== true) return false
    if (targets.runHold === true && HELD_RUN_COMMANDS.has(cmd)) return false             
    return targets.runBusy !== true && targets.runUnknown !== true && isRunCommandEnabled(cmd, runPhase)
  }
  return true
}

/**
 * Whether a submenu entry can be opened: Recent Project always, Recent Group / Flow with the Project
 * context, the layout density and alignment / layout with an open Flow.
 */
export function isSubmenuEnabled(entry: DesignerMenuEntry, targets: DesignerMenuTargets = ALL_MENU_TARGETS): boolean {
  if (entry.kind === 'density' || entry.kind === 'arrange') return targets.flow
  if (entry.kind === 'recent') return entry.recent === 'project' || targets.project
  return true
}

/** Toolbar zoom value: a Canvas zoom factor as a whole percent (1x when there is none). */
export function zoomPercent(zoom: number | null | undefined): number {
  return Math.round((zoom ?? 1) * 100)
}
