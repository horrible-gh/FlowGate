// what a card's context menu (right click on a Designer card) offers, by the server's rules.
// Pure: no Vue, no transport. The Canvas draws it with the shared ContextMenu (components/ui) and sends the chosen key
// back; the Center session acts on it.
//
// - Set Hold / Release Hold: every stored Graph card (a `tmp_` card not saved yet has no settings) of a
//   Flow the Graph engine may run (not one v0.1 owns, nor an ownership conflict: Hold means nothing there). The one that
//   changes the card's current Hold is offered; an unknown Hold uses the new-card default (OFF) for this menu.
//   the item waits only while the Flow's run is stopping or its status is not confirmed (409 graph_run_locked);
//   running / paused take it. Settings is never offered enabled on a done card (Q8, 409 graph_hold_done_node). A release
//   settles the run, so a running run opens the card at once.
// - Rewind (Graph Time Machine, WP answer 3): only on a done card of a Graph-owned Flow, for the card and every card
//   below it — the server finds those by the run's execution history (never the shown Graph or its draft). It waits
//   unless the Flow's run is confirmed idle (the server's the earlier implementation assessment decides the rest).
// - While another card action of the Flow is answered (a command, a Hold, an approval, a Time Machine) every item waits.
// - Discard… / Undo discard: every stored card of a Flow the Graph engine may run, whatever its run state — also while it
//   runs or waits for review (the server asks its AI to end). Discard… waits on a done card (409 graph_discard_done_node:
//   Rewind takes a done card back) and while another action is answered; it opens the confirmation (once, reason
//   optional). A discarded card offers only Undo discard and Delete (no Hold: it is never opened anyway). Delete is the
//   Canvas card delete, with its rule (`deletable`: no edit lock, an editable draft, the card's definition). a
//   running / paused run does not lock Delete (`deleteLock`). Delete joins the cards around it, so it waits
//   (`links_first`) while several cards are on both sides (`linksAmbiguous`).
// - Switch to Bug / Requirement: the first item, on the start card. Whether it is offered, waits and why is not decided
//   here: `kindSwitch` is what the Inspector's kind badge has for the card now (FlowCardKindSwitch, lent by the Shell),
//   whatever else the menu offers for it.
import type { FlowGraphSelection } from '../graph/flowGraph'
import type { FlowRunInfo } from '../graph/flowGraphSource'
import type { FlowEditLock } from './flowRunLock'

export type FlowCardMenuKey = 'switch_to_bug' | 'switch_to_requirement' | 'hold_set' | 'hold_release' | 'time_machine' | 'discard' | 'discard_cancel' | 'delete'

/** Why an item waits: the run locks it, its status is not confirmed, the card is done, the run is not idle, busy; or
 *  why it never comes back: the card's result is merged into the target branch or pushed. */
export type FlowCardMenuReason = 'run_locked' | 'run_unknown' | 'done_node' | 'run_not_idle' | 'busy' | 'links_first' | 'already_published'

export interface FlowCardMenuItem {
  readonly key: FlowCardMenuKey
  readonly disabled: boolean
  /** Why it is disabled, or null. */
  readonly reason: FlowCardMenuReason | null
  /** The message key of a reason that is not the menu's own (the kind switch's), or null / absent. */
  readonly reasonKey?: string | null
  /** A change the user should read twice (Rewind, Discard…). */
  readonly danger: boolean
}

/** The kind the card switches to, and the message key of why it cannot now (null: it can). */
export interface FlowCardKindSwitchOffer {
  readonly to: 'R' | 'B'
  readonly reasonKey: string | null
}

/** The start card's kind switch as the Inspector's kind badge has it: its rule, its reads and its call. */
export interface FlowCardKindSwitch {
  /** The card whose menu is open, read live (null: none); its state is read while it is watched. */
  watch(card: (() => FlowGraphSelection | null) | null): void
  /** What the watched card is offered now, or null (not a card that switches). */
  offer(): FlowCardKindSwitchOffer | null
  /** Switches the watched card to the other kind, at once. */
  run(): void
}

export interface FlowCardMenuInput {
  /** The card's state in the Flow's run (`done`, `open`, …), or null when the run has no node run of it. */
  readonly nodeStatus: string | null
  readonly gate?: boolean
  readonly gateRecoveryResetRequired?: boolean
  /** The card's result is merged into the target branch or pushed (absent: not told). */
  readonly alreadyPublished?: boolean
  /** The card's Hold, or null when not known. */
  readonly hold: boolean | null
  /** The card is a Graph node stored on the server (not a `tmp_` card of the draft, not a v0.1 document card). */
  readonly stored: boolean
  /** The Flow's edit lock (flowRunLock.ts): `run`, `unknown` or null. */
  readonly lock: FlowEditLock
  /** The Flow's run (null: none) and whether its status is confirmed. */
  readonly run: Pick<FlowRunInfo, 'status'> | null
  readonly known: boolean
  /** Which engine owns the Flow (`graph` …), or null. */
  readonly ownership: string | null
  /** Another action of the Flow is answered now. */
  readonly busy: boolean
  /** The source can hold cards / has the Time Machine. */
  readonly canHold: boolean
  readonly canTimeMachine: boolean
  /** the card is discarded (null / absent: not known, read as not discarded). */
  readonly discarded?: boolean | null
  /** the source can discard cards. */
  readonly canDiscard?: boolean
  /** the Canvas card delete takes the card now (absent: it does not). */
  readonly deletable?: boolean
  /** the lock Delete waits on (flowRunLock `discardDeleteLock`); absent: `lock`. */
  readonly deleteLock?: FlowEditLock
  /** several cards before and after the discarded card (edit/cardRemoval.ts `joinAmbiguous`): its arrows come first. */
  readonly linksAmbiguous?: boolean
  /** the card's kind switch as the kind badge has it; null / absent: none. */
  readonly kindSwitch?: FlowCardKindSwitchOffer | null
}

export const DONE_NODE_STATUS = 'done'

const item = (key: FlowCardMenuKey, reason: FlowCardMenuReason | null, danger = false): FlowCardMenuItem => ({
  key,
  disabled: reason !== null,
  reason,
  danger,
})

/** The kind switch item of an offer (none: no item). */
export function kindSwitchItems(offer: FlowCardKindSwitchOffer | null | undefined): FlowCardMenuItem[] {
  if (!offer) return []
  return [{
    key: offer.to === 'B' ? 'switch_to_bug' : 'switch_to_requirement',
    disabled: offer.reasonKey !== null,
    reason: null,
    reasonKey: offer.reasonKey,
    danger: false,
  }]
}

function holdLockReason(input: FlowCardMenuInput): FlowCardMenuReason | null {
  if (input.run?.status === 'stopping') return 'run_locked'
  return input.lock === 'unknown' ? 'run_unknown' : null
}

/** The card's menu items in their order (empty: the card has no menu). */
export function flowCardMenu(input: FlowCardMenuInput): FlowCardMenuItem[] {
  const items: FlowCardMenuItem[] = kindSwitchItems(input.kindSwitch)
  const done = input.nodeStatus === DONE_NODE_STATUS
  const busy = input.busy ? 'busy' : null
  const graphCard = input.stored && input.ownership !== 'v01' && input.ownership !== 'conflict'
  if (input.discarded === true) {
    if (!input.canDiscard || !graphCard) return items
    const lock = input.deleteLock !== undefined ? input.deleteLock : input.lock
    const locked = lock !== null || input.deletable !== true
    const reason = !locked && input.linksAmbiguous === true ? 'links_first' : null
    return [...items, item('discard_cancel', busy), { key: 'delete', disabled: locked || reason !== null, reason, danger: true }]
  }
  if (input.canHold && input.stored && input.ownership !== 'v01' && input.ownership !== 'conflict') {
    const locked = holdLockReason(input) ?? busy
    if (input.hold === true) items.push(item('hold_release', locked))
    else items.push(item('hold_set', (done ? 'done_node' : null) ?? locked))
  }
  const gateRework = input.gate === true && (input.nodeStatus === 'rejected' || (input.nodeStatus === 'pending' && input.gateRecoveryResetRequired === true))
  if (input.canTimeMachine && (done || gateRework) && input.ownership === 'graph') {
    let reason: FlowCardMenuReason | null = null
    if (!input.known) reason = 'run_unknown'
    else if (input.alreadyPublished === true) reason = 'already_published'
    else if (input.run?.status !== 'idle') reason = 'run_not_idle'
    items.push(item('time_machine', reason ?? busy, true))
  }
  if (input.canDiscard && graphCard) items.push(item('discard', (done ? 'done_node' : null) ?? busy, true))
  return items
}
