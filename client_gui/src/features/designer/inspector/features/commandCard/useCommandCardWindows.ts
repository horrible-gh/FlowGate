// The command card's detail windows: `commands` (the list is added to and edited here, never in the Inspector line)
// and `runs` (the run records). One window of each kind per card; drawn by CommandCardWindows, the Frame's windows
// host, so a selection change never closes them.
import { reactive } from 'vue'
import { commandDraftOf, type CommandCardFailure, type CommandDraft, type CommandFacts } from './commandCardModel'
import { sameCommandCard, type CommandCardRef } from './useCommandCard'

export type CommandCardWindowKind = 'commands' | 'runs'

export interface CommandCardWindow {
  readonly id: string
  readonly kind: CommandCardWindowKind
  readonly card: CommandCardRef
  /** commands: the form's lines and the one shown at the right. */
  drafts: CommandDraft[]
  selected: number | null
  /** commands: the list version the form started from (null until the list is read). */
  baseVersion: number | null
  busy: boolean
  failure: CommandCardFailure | null
  /** commands: [저장] was pressed, so a line's problem is named. */
  checked: boolean
  /** runs: the run shown (null: the newest) and the results whose output is unfolded. */
  runId: string | null
  unfolded: number[]
  readonly x: number
  readonly y: number
}

export const commandCardWindows = reactive<CommandCardWindow[]>([])

let opened = 0

function placed(): { x: number; y: number } {
  const offset = (opened++ % 6) * 28
  return { x: 300 + offset, y: 120 + offset }
}

/** Opens the card's window of `kind` (once). */
export function openCommandCardWindow(card: CommandCardRef, kind: CommandCardWindowKind): CommandCardWindow {
  const shown = commandCardWindows.find((win) => win.kind === kind && sameCommandCard(win.card, card))
  if (shown) return shown
  commandCardWindows.push({
    id: `${kind}:${card.flowId}:${card.nodeKey}:${opened}`,
    kind,
    card,
    drafts: [],
    selected: null,
    baseVersion: null,
    busy: false,
    failure: null,
    checked: false,
    runId: null,
    unfolded: [],
    ...placed(),
  })
  return commandCardWindows[commandCardWindows.length - 1]
}

/** The form starts again from the stored list. */
export function resetCommandCardWindow(win: CommandCardWindow, stored: readonly CommandFacts[], version: number): void {
  win.drafts = stored.map((facts) => commandDraftOf(facts))
  win.selected = win.drafts[0]?.id ?? null
  win.baseVersion = version
  win.failure = null
  win.checked = false
}

export function closeCommandCardWindow(win: CommandCardWindow): void {
  const index = commandCardWindows.indexOf(win)
  if (index !== -1) commandCardWindows.splice(index, 1)
}

/** Closes every window (a test starts clean). */
export function closeAllCommandCardWindows(): void {
  commandCardWindows.splice(0)
}
