// Pure rules of the command line: the commands of one AI run are one timeline entry, counted by phase and outcome.
import type {
  ActivityAnchor,
  CommandRequestActivity,
  CommandRunActivity,
  CommandState,
  CommandStatus,
  ConversationActivity,
} from './types'

/** The commands of one AI run (or the one command that names no run). */
export interface CommandGroup {
  kind: 'commands'
  /** `commands:<run id>`, or `command:<request id>` without a run. */
  id: string
  runId: string | null
  createdAt: string | null
  /** The commands this client holds, oldest first. */
  commands: CommandRequestActivity[]
  /** The server's count of the run; null when the server sent none. */
  total: number | null
  counts: Partial<Record<CommandStatus, number>> | null
  anchor: ActivityAnchor | null
}

/** A chat's activities with the commands folded into groups. */
export type GroupedActivity = Exclude<ConversationActivity, CommandRequestActivity | CommandRunActivity> | CommandGroup

const isPlaced = (anchor: ActivityAnchor | null | undefined): boolean => !!anchor && anchor.seq != null && !!anchor.position

/** One group per run at the place its first entry has in the list; every other activity stays as it is. */
export function groupCommands(activities: readonly ConversationActivity[]): GroupedActivity[] {
  const out: GroupedActivity[] = []
  const byRun = new Map<string, CommandGroup>()
  const add = (id: string, runId: string | null): CommandGroup => {
    const group: CommandGroup = { kind: 'commands', id, runId, createdAt: null, commands: [], total: null, counts: null, anchor: null }
    out.push(group)
    if (runId) byRun.set(runId, group)
    return group
  }
  for (const activity of activities) {
    if (activity.kind !== 'command' && activity.kind !== 'command_run') {
      out.push(activity)
      continue
    }
    const group = activity.runId
      ? byRun.get(activity.runId) ?? add(`commands:${activity.runId}`, activity.runId)
      : add(`command:${activity.id}`, null)
    if (!isPlaced(group.anchor)) group.anchor = activity.anchor ?? group.anchor
    if (activity.kind === 'command') {
      group.commands.push(activity)
      group.createdAt ??= activity.createdAt
    } else {
      group.total = activity.total
      group.counts = activity.counts
      group.createdAt = activity.createdAt ?? group.createdAt
    }
  }
  return out
}

/** Whether this client holds every command of the group. */
export function holdsEveryCommand(group: CommandGroup): boolean {
  return group.total === null || group.commands.length >= group.total
}

/** A decision on its way counts as decided at once. */
function statusOf(state: CommandState): CommandStatus {
  return state === 'approving' ? 'approved' : state === 'rejecting' ? 'rejected' : state
}

export type CommandPhase = 'waiting' | 'running' | 'done'

export interface CommandGroupView {
  phase: CommandPhase
  total: number
  /** Commands that ended, whatever the outcome. */
  finished: number
  /** Failed and timed out commands. */
  failed: number
  rejected: number
  /** The oldest command waiting for approval, while the group waits. */
  pending: CommandRequestActivity | null
}

/**
 * What the line of a group says. The held commands are counted when they are all there, so a decision shows at once;
 * otherwise the server's counts are used. The group runs until its AI run ends, also between two commands.
 */
export function commandGroupView(group: CommandGroup, activeRunId: string | null): CommandGroupView {
  let counts = group.counts ?? {}
  let total = group.total ?? 0
  if (holdsEveryCommand(group)) {
    counts = {}
    total = group.commands.length
    for (const command of group.commands) {
      const status = statusOf(command.state)
      counts[status] = (counts[status] ?? 0) + 1
    }
  }
  const count = (status: CommandStatus): number => counts[status] ?? 0
  const waiting = count('pending_approval')
  const open = waiting + count('approved') + count('running')
  const active = open > 0 || (group.runId !== null && group.runId === activeRunId)
  return {
    phase: waiting > 0 ? 'waiting' : active ? 'running' : 'done',
    total,
    finished: total - open,
    failed: count('failed') + count('timed_out'),
    rejected: count('rejected'),
    pending: waiting > 0 ? group.commands.find((command) => command.state === 'pending_approval') ?? null : null,
  }
}

/** `known` with every command of `fresh` in its newest form; the ones `known` misses follow at the end. */
export function mergeCommands(known: readonly CommandRequestActivity[], fresh: readonly CommandRequestActivity[]): CommandRequestActivity[] {
  const newest = new Map(fresh.map((command) => [command.id, command]))
  const ids = new Set(known.map((command) => command.id))
  return [...known.map((command) => newest.get(command.id) ?? command), ...fresh.filter((command) => !ids.has(command.id))]
}

/** A read of the whole run in its order. A command `known` saw ending stays as it is: it cannot open again, so the read is older. */
export function mergeStoredCommands(known: readonly CommandRequestActivity[], stored: readonly CommandRequestActivity[]): CommandRequestActivity[] {
  const ids = new Set(stored.map((command) => command.id))
  const ended = new Map(known.filter((command) => !isOpenCommand(command)).map((command) => [command.id, command]))
  // The read is limited too: the ones it leaves out are older than it, or were asked for after it.
  const firstShared = known.findIndex((command) => ids.has(command.id))
  const older = known.slice(0, Math.max(firstShared, 0))
  const later = known.slice(older.length).filter((command) => !ids.has(command.id))
  return [...older, ...stored.map((command) => ended.get(command.id) ?? command), ...later]
}

/** How many commands the group has: the server's count, or more when this client already knows more. */
export function commandTotal(group: CommandGroup, commands: readonly CommandRequestActivity[]): number {
  return Math.max(group.total ?? 0, group.commands.length, commands.length)
}

/**
 * Whether one of `commands` ended without this client seeing how: the activity read lists every open command, so an open
 * one it no longer lists has ended.
 */
export function hasUnseenEnd(group: CommandGroup, commands: readonly CommandRequestActivity[]): boolean {
  const listed = new Set(group.commands.map((command) => command.id))
  return commands.some((command) => isOpenCommand(command) && !listed.has(command.id))
}

/** A command and its number in the run; '?' while it is unknown how many commands were asked for before it. */
export interface CommandRow {
  command: CommandRequestActivity
  number: number | '?'
}

/** The missing commands come before the newest ones, but an open command at the start can be older than some of them. */
export function commandRows(commands: readonly CommandRequestActivity[], total: number): CommandRow[] {
  const missing = total - commands.length
  const firstEnded = commands.findIndex((command) => !isOpenCommand(command))
  const unsure = missing <= 0 ? 0 : firstEnded < 0 ? commands.length : firstEnded
  return commands.map((command, index) => ({ command, number: index < unsure ? '?' : missing + index + 1 }))
}

const OPEN_STATES: readonly CommandState[] = ['pending_approval', 'approving', 'rejecting', 'approved', 'running']
const FAILED_STATES: readonly CommandState[] = ['failed', 'timed_out']
const STOPPED_STATES: readonly CommandState[] = [...FAILED_STATES, 'rejected', 'cancelled']

/** Still waiting for a decision or a result. Every other state is final. */
const isOpenCommand = (command: CommandRequestActivity): boolean => OPEN_STATES.includes(command.state)

/** Failed or timed out: what the list's failure filter shows. */
export const isFailedCommand = (command: CommandRequestActivity): boolean => FAILED_STATES.includes(command.state)

/** A command that did not succeed for any reason: it has an error to open. */
export const isStoppedCommand = (command: CommandRequestActivity): boolean => STOPPED_STATES.includes(command.state)

export function formatCommandDuration(ms: number): string {
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(ms < 10000 ? 2 : 1)} s`
}
