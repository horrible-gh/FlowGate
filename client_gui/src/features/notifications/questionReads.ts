// When the question rows of the bell read again on their own. A row reads its document once and again when something says
// it changed; what is here covers the two cases nothing tells: a read that failed, and an AI run whose end is not heard.
// The server counts the reads of an address by the hour, and the bodies of all documents (and the AI activity of all Flows)
// are one address, so both wait longer after every try instead of following the poll of the lists.
import { onScopeDispose, watch } from 'vue'
import { reviewActivityRead, type ReviewActivity } from '@/features/document'

/** The wait before the first try; each later one is twice as long, up to the longest. */
export const READ_AGAIN_FIRST_MS = 30_000
const READ_AGAIN_LONGEST_MS = 300_000

const longer = (wait: number) => Math.min(wait * 2, READ_AGAIN_LONGEST_MS)

/** reading: no answer yet; failed: the last read failed or did not give what the row needs; settled: it did. */
export type ReadOutcome = 'reading' | 'failed' | 'settled'

/**
 * Reads one resource again while its last read failed, and stops once it settled. A read started by anything else takes the
 * place of the waiting one. It ends with the component.
 */
export function useReadRetry(outcome: () => ReadOutcome, again: () => void): void {
  let wait = READ_AGAIN_FIRST_MS
  let timer: ReturnType<typeof setTimeout> | undefined
  // Every step counts: a failure, the read after it and the next failure may all come before the view is updated.
  watch(outcome, (now) => {
    clearTimeout(timer)
    if (now === 'settled') wait = READ_AGAIN_FIRST_MS
    if (now !== 'failed') return
    timer = setTimeout(again, wait)
    wait = longer(wait)
  }, { immediate: true, flush: 'sync' })
  onScopeDispose(() => clearTimeout(timer))
}

interface ActivityMember {
  readonly wanted: () => boolean
  readonly take: (read: Promise<ReviewActivity>) => Promise<void>
}

interface ActivityPoll {
  readonly members: Set<ActivityMember>
  timer: ReturnType<typeof setTimeout> | undefined
  wait: number
  reading: boolean
}

// One poll per Flow, shared by the rows of all its documents; it goes with the last of them.
const polls = new Map<string, ActivityPoll>()

const wantedByAny = (poll: ActivityPoll) => [...poll.members].some((member) => member.wanted())

function stop(poll: ActivityPoll): void {
  clearTimeout(poll.timer)
  poll.wait = READ_AGAIN_FIRST_MS
}

function plan(flowId: string, poll: ActivityPoll): void {
  clearTimeout(poll.timer)
  poll.timer = setTimeout(() => { void readActivity(flowId, poll) }, poll.wait)
}

async function readActivity(flowId: string, poll: ActivityPoll): Promise<void> {
  poll.reading = true
  poll.wait = longer(poll.wait)
  const read = reviewActivityRead(flowId)
  await Promise.allSettled([...poll.members].map((member) => member.take(read)))
  poll.reading = false
  if (wantedByAny(poll)) plan(flowId, poll)
  else stop(poll)
}

/**
 * Reads the AI activity of a Flow again while any row of the Flow wants it: one read for all of them, given to each with
 * `take`. A row that starts to want it starts the waits over.
 */
export function useFlowActivityPoll(flowId: string, wanted: ActivityMember['wanted'], take: ActivityMember['take']): void {
  const poll: ActivityPoll = polls.get(flowId) ?? { members: new Set(), timer: undefined, wait: READ_AGAIN_FIRST_MS, reading: false }
  polls.set(flowId, poll)
  const member: ActivityMember = { wanted, take }
  poll.members.add(member)
  // While a read is on its way it plans the next one itself.
  const changed = (starts: boolean) => {
    if (starts) {
      poll.wait = READ_AGAIN_FIRST_MS
      if (!poll.reading) plan(flowId, poll)
    } else if (!poll.reading && !wantedByAny(poll)) stop(poll)
  }
  watch(wanted, changed, { immediate: true, flush: 'sync' })
  onScopeDispose(() => {
    poll.members.delete(member)
    if (poll.members.size === 0) polls.delete(flowId)
    changed(false)
  })
}
