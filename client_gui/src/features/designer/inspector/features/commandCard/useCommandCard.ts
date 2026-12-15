// The command card's list and runs, shared by its Inspector lines and its detail windows. A card's state is kept per
// (Flow, node key): a window may outlive the selection of its card. While a run is going on the card is read again
// every second and a half; a write or a started run follows its own answer at once.
import { computed, reactive, watch, type ComputedRef } from 'vue'
import {
  cardCommandsErrorOf,
  cardCommandsRead,
  cardCommandsRun,
  cardCommandsRuns,
  cardCommandsWrite,
  type CardCommand,
  type CardCommandRun,
  type CardCommands,
} from '@/features/document'
import { inspectorCardNodeKey, type InspectorTarget } from '../../inspectorTarget'
import type { InspectorFlowWritable } from '../../inspectorHost'
import { commandCardFailure, type CommandCardFailure } from './commandCardModel'

export const COMMAND_NODE_TYPE = 'exec'
export const COMMAND_CARD_POLL_MS = 1500

/** A stored command card: its Flow, node key and the name its windows show. */
export interface CommandCardRef {
  readonly flowId: string
  readonly nodeKey: string
  /** `F105-3` when the card has a number, else ''. */
  readonly short: string
  readonly title: string
}

export interface CommandCardState {
  status: 'idle' | 'loading' | 'ready' | 'error'
  data: CardCommands | null
  failure: CommandCardFailure | null
  /** null until a window asked for them. */
  runs: CardCommandRun[] | null
  runsStatus: 'idle' | 'loading' | 'ready' | 'error'
  /** A run is being started from this screen. */
  starting: boolean
  timer: ReturnType<typeof setTimeout> | null
}

export type CommandCardWrite<T> = { readonly ok: true; readonly value: T } | { readonly ok: false; readonly failure: CommandCardFailure }

const states = reactive(new Map<string, CommandCardState>())

export const commandCardKey = (card: { flowId: string; nodeKey: string }) => `${card.flowId}\n${card.nodeKey}`
export const sameCommandCard = (a: CommandCardRef | null, b: CommandCardRef | null) => !!a && !!b && commandCardKey(a) === commandCardKey(b)

/** The stored command card of a target, or null (another kind of card, a `tmp_` card). */
export function commandCardOf(target: InspectorTarget | null): CommandCardRef | null {
  if (!target || target.nodeType !== COMMAND_NODE_TYPE) return null
  const nodeKey = inspectorCardNodeKey(target)
  return nodeKey ? { flowId: target.flowId, nodeKey, short: target.cardRef?.short ?? '', title: target.title } : null
}

export function commandCardState(card: { flowId: string; nodeKey: string }): CommandCardState {
  const key = commandCardKey(card)
  let state = states.get(key)
  if (!state) {
    states.set(key, { status: 'idle', data: null, failure: null, runs: null, runsStatus: 'idle', starting: false, timer: null })
    state = states.get(key)!
  }
  return state
}

function follow(card: CommandCardRef, state: CommandCardState): void {
  if (state.timer !== null) clearTimeout(state.timer)
  state.timer = null
  if (!state.data?.running) return
  state.timer = setTimeout(() => {
    state.timer = null
    void commandCardLoad(card)
  }, COMMAND_CARD_POLL_MS)
}

/** Reads the card's list (and its runs, once a window asked for them). */
export async function commandCardLoad(card: CommandCardRef): Promise<void> {
  const state = commandCardState(card)
  if (state.status === 'idle' || state.status === 'error') state.status = 'loading'
  try {
    const wasRunning = state.data?.running === true
    state.data = await cardCommandsRead(card.flowId, card.nodeKey)
    state.status = 'ready'
    state.failure = null
    if (state.runs !== null && (state.data.running || wasRunning)) await commandCardLoadRuns(card)
  } catch (error) {
    state.failure = commandCardFailure(cardCommandsErrorOf(error))
    if (state.data === null) state.status = 'error'
  }
  follow(card, state)
}

export async function commandCardLoadRuns(card: CommandCardRef): Promise<void> {
  const state = commandCardState(card)
  if (state.runs === null) state.runsStatus = 'loading'
  try {
    state.runs = await cardCommandsRuns(card.flowId, card.nodeKey)
    state.runsStatus = 'ready'
  } catch {
    if (state.runs === null) state.runsStatus = 'error'
  }
}

/** Refused before it is sent: the Flow's archive answer is not "open" (the read only Flow line). */
const READ_ONLY: CommandCardWrite<never> = { ok: false, failure: { key: 'flow_disposed', message: '', index: null } }

/**
 * Replaces the card's list with `commands`, measured against the version last read. `writable`: the host's archive check
 * the write waits for (none = it is sent).
 */
export async function commandCardSave(card: CommandCardRef, commands: readonly CardCommand[], expectedVersion: number | null, writable?: InspectorFlowWritable): Promise<CommandCardWrite<CardCommands>> {
  const state = commandCardState(card)
  const allowed = writable?.(card.flowId) ?? true
  if (allowed !== true && !(await allowed)) return READ_ONLY
  try {
    const data = await cardCommandsWrite(card.flowId, card.nodeKey, commands, expectedVersion)
    state.data = data
    state.status = 'ready'
    state.failure = null
    return { ok: true, value: data }
  } catch (error) {
    const failure = commandCardFailure(cardCommandsErrorOf(error))
    if (failure.key === 'commands_changed' || failure.key === 'commands_running') void commandCardLoad(card)
    return { ok: false, failure }
  }
}

/** Starts a run of the card's commands and follows it until it ends (after the host's archive check, as a save). */
export async function commandCardStart(card: CommandCardRef, writable?: InspectorFlowWritable): Promise<CommandCardWrite<CardCommandRun>> {
  const state = commandCardState(card)
  if (state.starting) return { ok: false, failure: { key: 'commands_running', message: '', index: null } }
  state.starting = true
  try {
    const allowed = writable?.(card.flowId) ?? true
    if (allowed !== true && !(await allowed)) return READ_ONLY
    const run = await cardCommandsRun(card.flowId, card.nodeKey)
    if (state.runs !== null) state.runs = [run, ...state.runs.filter((item) => item.commandRunId !== run.commandRunId)]
    await commandCardLoad(card)
    return { ok: true, value: run }
  } catch (error) {
    const failure = commandCardFailure(cardCommandsErrorOf(error))
    void commandCardLoad(card)
    return { ok: false, failure }
  } finally {
    state.starting = false
  }
}

export interface CommandCardView {
  readonly card: ComputedRef<CommandCardRef | null>
  readonly state: ComputedRef<CommandCardState | null>
}

/**
 * The selected command card and its state. It is read when the card is selected and again whenever the Canvas read
 * a different summary of it (another screen changed the list, the Flow's run started its commands).
 */
export function useCommandCard(target: () => InspectorTarget | null): CommandCardView {
  const card = computed(() => commandCardOf(target()))
  const state = computed(() => (card.value ? commandCardState(card.value) : null))
  watch(
    () => [card.value ? commandCardKey(card.value) : null, JSON.stringify(target()?.commands ?? null)],
    () => {
      if (card.value) void commandCardLoad(card.value)
    },
    { immediate: true },
  )
  return { card, state }
}

/** Forgets every card (a test starts clean). */
export function resetCommandCards(): void {
  for (const state of states.values()) if (state.timer !== null) clearTimeout(state.timer)
  states.clear()
}
