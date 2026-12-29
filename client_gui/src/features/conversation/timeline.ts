// pure timeline rules. Messages, command requests, work changes and status
// events are ONE flow: nothing is pinned under the log, and a new message after
// an activity pushes that activity up like any other entry. Command requests
// (one entry per AI run) and run changes are placed by their server anchor, not by their time.
import { type CommandGroup, groupCommands, type GroupedActivity } from './commandGroup'
import type {
  AttachmentRequestActivity,
  CaseSelfCheckActivity,
  CommandRequestActivity,
  ConversationActivity,
  ConversationTurn,
  EvidenceDeleteRequestActivity,
  StatusActivity,
  WorkChangeActivity,
  ProviderOrigin,
  SendAction,
  TurnText,
  WorkChangeFile,
} from './types'

/**
 * A: why a send failed, shown briefly on its bubble — a class of the HTTP status (no answer =
 * `network`), the status itself and the server's diagnostic when available.
 */
export type SendFailureReason = 'rejected' | 'forbidden' | 'not_found' | 'conflict' | 'server' | 'network'
export interface SendFailure {
  reason: SendFailureReason
  status: number | null
  detail?: string
  code?: string
}

/** The bubble's failure of an HTTP status (null = the request got no answer). */
export function sendFailureOf(status: number | null): SendFailure {
  if (status == null) return { reason: 'network', status: null }
  if (status === 401 || status === 403) return { reason: 'forbidden', status }
  if (status === 404) return { reason: 'not_found', status }
  if (status === 409) return { reason: 'conflict', status }
  if (status >= 500) return { reason: 'server', status }
  return { reason: 'rejected', status }
}

/** A message the composer has sent but the server has not numbered yet (L0004 §2-17). */
export interface PendingTurn {
  localId: string
  idempotencyKey: string
  body: string
  basedOnSeq: number
  createdAt: string
  failed: boolean
  /**
   * the AI (`selectedProviderId`) chosen at the moment the message was sent. Empty = no
   * selection. Set once when the pending turn is made and never changed: the send action of the first try and of
   * every retry runs on this AI, whatever the picker shows later.
   */
  providerId: string
  /** how `providerId` was chosen, pinned with it (sent with the AI call). Absent = not known. */
  providerOrigin?: ProviderOrigin
  /**
   * the send-time action (action after sending) of the message's own Flow at the moment it was sent. Set
   * once like `providerId`: the action runs on this value even when the screen shows another Flow by the time the
   * server accepts the message. Absent = read the current setting (a pending turn made before this field existed).
   */
  sendAction?: SendAction
  /** A: why the last attempt failed (set with `failed`, cleared when a retry starts). */
  failure?: SendFailure | null
  /** When a failed message is sent again by itself (ms since the epoch). Absent = only its retry sends it. */
  resendAt?: number | undefined
  /**
   * the first message of a new chat, shown from the press of send on (before its chat exists):
   * the create intent its chat is made with, kept so a try after a failure or an F5 asks for the same chat.
   */
  createIntentId?: string
  /**
   * ids of the uploaded message images this message carries (kept with the message, so a retry
   * and an F5 send the same images under the same idempotency key).
   */
  images?: string[]
  /** the pasted text files this message carries, kept with it like the images. */
  texts?: TurnText[]
  /** The stamp of the stored draft its text was sent from: that draft goes once a resend is stored. */
  draftStamp?: string | null
  /** The once quick messages that went with it (DraftSendSnapshot.quickPresses). Not kept over F5: they are off then. */
  quickPresses?: Readonly<Record<number, number>> | undefined
  /** Id of the uploaded voice recording this message carries (sent again with the same key on retry and after F5). */
  audio?: string
}

export type TimelineItem =
  | {
      kind: 'message'; key: string; turn: ConversationTurn; pending: boolean; failed: boolean; localId: string | null; failure?: SendFailure | null
      /** When the failed message is sent again by itself (see PendingTurn). */
      resendAt?: number
      /** sent while the AI answered; the AI answers it once the current answer ends (waiting). */
      waiting?: boolean
    }
  | { kind: 'boundary'; key: string }
  | { kind: 'commands'; key: string; activity: CommandGroup }
  | { kind: 'change'; key: string; activity: WorkChangeActivity }
  | { kind: 'status'; key: string; activity: StatusActivity }
  | { kind: 'attachments'; key: string; activity: AttachmentRequestActivity }
  | { kind: 'evidence_deletes'; key: string; activity: EvidenceDeleteRequestActivity }
  | { kind: 'case_self_check'; key: string; activity: CaseSelfCheckActivity }

function timeOf(iso: string | null | undefined): number | null {
  if (!iso) return null
  const ms = Date.parse(iso)
  return Number.isNaN(ms) ? null : ms
}

/**
 * Insert in seq order, ignoring a seq already present unless its message is newer. The edge context changes without a
 * new message version (a permission is taken, used or given back), so the newest read of it is kept. Returns a new array.
 */
export function mergeTurns(current: readonly ConversationTurn[], incoming: readonly ConversationTurn[]): ConversationTurn[] {
  const bySeq = new Map<number, ConversationTurn>()
  for (const turn of current) if (turn.seq > 0) bySeq.set(turn.seq, turn)
  for (const turn of incoming) {
    if (turn.seq <= 0) continue
    const shown = bySeq.get(turn.seq)
    const newer = (turn.messageVersion ?? 1) - (shown?.messageVersion ?? 1)
    if (!shown || newer > 0) bySeq.set(turn.seq, turn)
    else if (newer === 0 && JSON.stringify(shown.edgeContext ?? null) !== JSON.stringify(turn.edgeContext ?? null)) {
      bySeq.set(turn.seq, { ...shown, edgeContext: turn.edgeContext ?? null })
    }
  }
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq)
}

/** Replace an activity with the same id (a state update) or add it. Returns a new array. */
export function upsertActivity(current: readonly ConversationActivity[], activity: ConversationActivity): ConversationActivity[] {
  const at = current.findIndex((a) => a.id === activity.id)
  if (at < 0) return [...current, activity]
  const next = current.slice()
  next.splice(at, 1, activity)
  return next
}

/**
 * The activity list after a full server read: this client's status events stay,
 * every command request / run change is the server's, and one the server no longer lists is
 * dropped. A command in `held` stays on screen as it is — an in-flight decision's
 * optimistic state stands until that decision answers. A 403 the user already got for a
 * command (decisionForbidden) carries over, so its buttons stay hidden.
 */
export function replaceServerActivities(
  current: readonly ConversationActivity[],
  server: readonly ConversationActivity[],
  held: readonly string[] = [],
): ConversationActivity[] {
  const commandsNow = new Map<string, CommandRequestActivity>()
  for (const a of current) if (a.kind === 'command') commandsNow.set(a.id, a)
  const fromServer = server.map((activity): ConversationActivity => {
    if (activity.kind !== 'command') return activity
    const now = commandsNow.get(activity.id)
    if (now && held.includes(activity.id)) return now
    return now?.decisionForbidden ? { ...activity, decisionForbidden: true } : activity
  })
  // B: a recorded chat error comes back from the server as a status line; the server's copy
  // replaces the one this client placed (same id), so it is never shown twice.
  const serverIds = new Set(fromServer.map((a) => a.id))
  return [...current.filter((a) => a.kind === 'status' && !serverIds.has(a.id)), ...fromServer]
}

function activityItem(activity: GroupedActivity): TimelineItem {
  if (activity.kind === 'commands') return { kind: 'commands', key: activity.id, activity }
  const key = `${activity.kind}:${activity.id}`
  if (activity.kind === 'change') return { kind: 'change', key, activity }
  if (activity.kind === 'attachments') return { kind: 'attachments', key, activity }
  if (activity.kind === 'evidence_deletes') return { kind: 'evidence_deletes', key, activity }
  if (activity.kind === 'case_self_check') return { kind: 'case_self_check', key, activity }
  return { kind: 'status', key, activity }
}

/**
 * A run known only by its count, asked for before the oldest loaded turn, waits for its own messages: it is shown once
 * scrolling up has loaded them, so the runs of a long chat do not pile up above the newest page.
 */
function isAboveLoadedTurns(activity: GroupedActivity, turns: readonly ConversationTurn[]): boolean {
  if (activity.kind !== 'commands' || activity.commands.length > 0) return false
  const oldest = turns[0]?.seq ?? 0
  return oldest > 1 && activity.anchor?.seq != null && activity.anchor.seq < oldest
}

/**
 * One list. Turns keep their server order (seq). The commands of a run (one entry) or a run change go where
 * the server anchored it — before or after turn `anchor.seq` — and never by its
 * `createdAt`: an anchor older than the loaded turns lands before them, one past the loaded
 * turns after them, and an activity the server could not place yet stays after every turn
 * until a later read places it. Status events are this client's own (run started / finished):
 * they keep the time rule — in front of the first turn later than them, an untimed one last.
 *
 * a run's result line (stopped / failed / no reply) belongs to that run, not to the time the run ended.
 * It goes right after the last entry of its run on screen (its reply, command or change). A run with no entry
 * on screen keeps the time rule, and a command or change of another run made later than the line stays below it —
 * so a call that follows a stopped one never pushes the stop line under its own commands.
 *
 * A: a failed message goes where it was sent — right after the turn its `basedOnSeq` saw (and
 * that turn's after-anchors), in front of every later turn — so a message that succeeded after it never shows above
 * it. The place is the seq, never `createdAt` (client and server clocks differ). Failed messages at one place keep
 * their outbox order. A message still on its way, and a failed one sent after the last loaded turn, stays last in
 * outbox order: the newest thing this client knows. A retry is a new send — it goes last, then to its server seq.
 *
 * `imageUrl`: the content address of an uploaded image, so a message not stored yet shows the images it carries.
 */
export function buildTimeline(
  turns: readonly ConversationTurn[],
  listed: readonly ConversationActivity[],
  pending: readonly PendingTurn[],
  readSeq = 0,
  imageUrl?: (imageId: string) => string,
): TimelineItem[] {
  const activities = groupCommands(listed).filter((activity) => !isAboveLoadedTurns(activity, turns))
  // Runs that have an entry of their own on screen: their result lines follow that entry (placed after the pass).
  const shownRuns = new Set<string>()
  for (const turn of turns) if (turn.sourceRunId) shownRuns.add(turn.sourceRunId)
  for (const activity of activities) if (activity.kind !== 'status' && activity.runId) shownRuns.add(activity.runId)
  const sortedStatuses = activities
    .map((activity, index) => ({ activity, index, at: timeOf(activity.createdAt) }))
    .filter((s) => s.activity.kind === 'status')
    .sort((a, b) => {
      if (a.at == null || b.at == null) return a.at == null && b.at == null ? a.index - b.index : a.at == null ? 1 : -1
      return a.at - b.at || a.index - b.index
    })
  const runOf = (activity: GroupedActivity): string | null => (activity.kind === 'status' ? activity.runId ?? null : null)
  const statuses = sortedStatuses.filter((s) => !shownRuns.has(runOf(s.activity) ?? ''))
  const runLines = new Map<string, GroupedActivity[]>()
  for (const s of sortedStatuses) {
    const runId = runOf(s.activity)
    if (runId && shownRuns.has(runId)) runLines.set(runId, [...(runLines.get(runId) ?? []), s.activity])
  }
  const anchored: Array<{ activity: GroupedActivity; index: number; seq: number; after: boolean }> = []
  const unplaced: GroupedActivity[] = []
  activities.forEach((activity, index) => {
    if (activity.kind === 'status') return
    const anchor = activity.anchor
    if (anchor && anchor.seq != null && anchor.position) anchored.push({ activity, index, seq: anchor.seq, after: anchor.position === 'after' })
    else unplaced.push(activity)
  })
  // Same place: before-anchors first, then a run's commands ahead of its change, then list order.
  anchored.sort((a, b) => a.seq - b.seq || Number(a.after) - Number(b.after) || kindRank(a.activity) - kindRank(b.activity) || a.index - b.index)

  const lastSeq = turns.length > 0 ? turns[turns.length - 1].seq : 0
  const placedFailed = pending
    .map((p, index) => ({ p, index }))
    .filter(({ p }) => p.failed && p.basedOnSeq < lastSeq)
    .sort((a, b) => a.p.basedOnSeq - b.p.basedOnSeq || a.index - b.index)
    .map(({ p }) => p)
  const trailing = pending.filter((p) => !placedFailed.includes(p))

  const boundarySeq = firstUnreadSeq(turns, readSeq)
  const out: TimelineItem[] = []
  let nextAnchored = 0
  let nextStatus = 0
  let nextFailed = 0
  // A command / change keeps its server place; a timed status line older than it goes above it.
  const pushActivity = (activity: GroupedActivity): void => {
    const madeAt = timeOf(activity.createdAt)
    while (nextStatus < statuses.length && madeAt != null && statuses[nextStatus].at != null && statuses[nextStatus].at! < madeAt) {
      out.push(activityItem(statuses[nextStatus].activity))
      nextStatus += 1
    }
    out.push(activityItem(activity))
  }
  for (const turn of turns) {
    // Failed messages sent before this turn existed: after the previous turn and its after-anchors. A status event
    // older than such a message goes ahead of it; its own send_failed line (recorded after it) stays below it.
    while (nextFailed < placedFailed.length && placedFailed[nextFailed].basedOnSeq < turn.seq) {
      const failedAt = timeOf(placedFailed[nextFailed].createdAt)
      while (nextStatus < statuses.length && failedAt != null && statuses[nextStatus].at != null && statuses[nextStatus].at! < failedAt) {
        out.push(activityItem(statuses[nextStatus].activity))
        nextStatus += 1
      }
      out.push(pendingItem(placedFailed[nextFailed], imageUrl))
      nextFailed += 1
    }
    while (nextAnchored < anchored.length) {
      const a = anchored[nextAnchored]
      if (a.seq > turn.seq || (a.seq === turn.seq && a.after)) break
      pushActivity(a.activity)
      nextAnchored += 1
    }
    const turnAt = timeOf(turn.createdAt)
    while (nextStatus < statuses.length && turnAt != null && statuses[nextStatus].at != null && statuses[nextStatus].at! < turnAt) {
      out.push(activityItem(statuses[nextStatus].activity))
      nextStatus += 1
    }
    if (turn.seq === boundarySeq) out.push({ kind: 'boundary', key: `boundary:${turn.seq}` })
    out.push({ kind: 'message', key: `turn:${turn.seq}`, turn, pending: false, failed: false, localId: null })
    while (nextAnchored < anchored.length && anchored[nextAnchored].seq === turn.seq && anchored[nextAnchored].after) {
      pushActivity(anchored[nextAnchored].activity)
      nextAnchored += 1
    }
  }
  for (; nextAnchored < anchored.length; nextAnchored++) pushActivity(anchored[nextAnchored].activity)
  for (const activity of unplaced) pushActivity(activity)
  for (; nextStatus < statuses.length; nextStatus++) out.push(activityItem(statuses[nextStatus].activity))
  for (const p of trailing) out.push(pendingItem(p, imageUrl))
  return runLines.size > 0 ? withRunLines(out, runLines) : out
}

/** Each run's result lines right after the last entry of that run in `items`. */
function withRunLines(items: readonly TimelineItem[], runLines: ReadonlyMap<string, readonly GroupedActivity[]>): TimelineItem[] {
  const lastOf = new Map<string, number>()
  items.forEach((item, index) => {
    const runId = item.kind === 'message' ? item.turn.sourceRunId : item.kind === 'boundary' || item.kind === 'status' ? null : item.activity.runId
    if (runId && runLines.has(runId)) lastOf.set(runId, index)
  })
  const after = new Map<number, GroupedActivity[]>()
  for (const [runId, index] of lastOf) after.set(index, [...(after.get(index) ?? []), ...(runLines.get(runId) ?? [])])
  const out: TimelineItem[] = []
  items.forEach((item, index) => {
    out.push(item)
    for (const line of after.get(index) ?? []) out.push(activityItem(line))
  })
  return out
}

function pendingItem(p: PendingTurn, imageUrl?: (imageId: string) => string): TimelineItem {
  // Only the ids are kept with the message; the size and type are not needed to show the image.
  const images = imageUrl && p.images?.length
    ? p.images.map((imageId) => ({ imageId, mediaType: '', size: 0, width: 0, height: 0, url: imageUrl(imageId) }))
    : null
  return {
    kind: 'message',
    key: `local:${p.localId}`,
    turn: { seq: 0, speaker: 'user', body: p.body, basedOnSeq: p.basedOnSeq, createdAt: p.createdAt, ...(images ? { images } : {}), ...(p.texts?.length ? { texts: p.texts } : {}) },
    pending: !p.failed,
    failed: p.failed,
    localId: p.localId,
    failure: p.failed ? p.failure ?? null : null,
    ...(p.failed && p.resendAt !== undefined ? { resendAt: p.resendAt } : {}),
  }
}

// At the same place: a run's commands, then its change, its attachment requests, its evidence delete requests, its self-checks.
const KIND_RANK: Readonly<Partial<Record<GroupedActivity['kind'], number>>> = { commands: 0, attachments: 2, evidence_deletes: 3, case_self_check: 4 }

function kindRank(activity: GroupedActivity): number {
  return KIND_RANK[activity.kind] ?? 1
}

/** Seq of the first unread turn when some turn above it was read, else 0. */
export function firstUnreadSeq(turns: readonly ConversationTurn[], readSeq: number): number {
  if (readSeq <= 0) return 0
  if (!turns.some((t) => t.seq > 0 && t.seq <= readSeq)) return 0
  return turns.find((t) => t.seq > readSeq)?.seq ?? 0
}

/**
 * Totals of a run change (file count, added / removed, representative file). The
 * server totals win; a total it leaves null is summed from the files that have numbers, and
 * stays null when none has (binary only) — "no numbers" is not "0 lines".
 */
export function summarizeChange(change: Pick<WorkChangeActivity, 'files' | 'filesChanged' | 'insertions' | 'deletions'>): {
  fileCount: number
  added: number | null
  removed: number | null
  firstPath: string | null
  firstName: string | null
} {
  const files = change.files
  const sum = (pick: (f: WorkChangeFile) => number | null): number | null => {
    const known = files.map(pick).filter((n): n is number => n != null)
    return known.length > 0 ? known.reduce((n, v) => n + Math.max(0, v), 0) : null
  }
  const added = change.insertions ?? sum((f) => f.insertions)
  const removed = change.deletions ?? sum((f) => f.deletions)
  const firstPath = files[0]?.path ?? null
  const firstName = firstPath ? firstPath.split('/').pop() || firstPath : null
  return { fileCount: Math.max(change.filesChanged || 0, files.length), added, removed, firstPath, firstName }
}

function pad(n: number): string {
  return String(n).padStart(2, '0')
}

function sameDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()
}

/** Message time: `HH:mm` today, `MM/DD HH:mm` otherwise; the raw text when unparsable. */
export function formatTimelineTime(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`
  return sameDay(d, now) ? hm : `${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${hm}`
}

/** Chat list meta: `today` / `yesterday` markers or `MM/DD`; null when there is no date. */
export function chatListDate(iso: string | null | undefined, now: Date = new Date()): { kind: 'today' | 'yesterday'; text: string } | { kind: 'date'; text: string } | null {
  if (!iso) return null
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return null
  if (sameDay(d, now)) return { kind: 'today', text: `${pad(d.getHours())}:${pad(d.getMinutes())}` }
  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  if (sameDay(d, yesterday)) return { kind: 'yesterday', text: '' }
  return { kind: 'date', text: `${pad(d.getMonth() + 1)}/${pad(d.getDate())}` }
}
