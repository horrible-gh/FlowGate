// The automatic merge window opener of the Designer on one conflict card: the card's candidate rows, the server's merge reads, and the open call.
import { effectScope, ref, type Ref } from 'vue'
import { onTestFinished, vi } from 'vitest'
import { useMergeAutoOpen, type MergeAutoCandidate } from '@/features/designer/inspector/features/merge/useMergeAutoOpen'
import { toCardMergeState, type CardMergeState } from '@/features/document/api/cardMerge'
import { apiFake, type Reply, type ReplyInput } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'

const READ_PATH = '/api/v1/flows/f/nodes/n/merge'

/** The conflict card `f` / `n` as the opener sees it: the signature is what makes another read worth it. */
export function mergeAutoCandidate(signature = '1', attemptId = 'a'): MergeAutoCandidate {
  return { flowId: 'f', nodeKey: 'n', attemptId, signature }
}

/**
 * The merge state the server answers: `running` while an automatic try still works (the card is catching up), `exhausted`
 * once the third try ended with conflicts left (a person has to choose). The last try ended long before the opener's clock.
 */
function mergeAutoBody(status: 'running' | 'exhausted' = 'running', attemptId = 'a') {
  const running = status === 'running'
  return {
    flow_id: 'f',
    node_key: 'n',
    attempt_id: attemptId,
    state: running ? 'catching_up' : 'needs_choice',
    integration_status: 'conflict',
    auto_resolve: {
      state: status,
      attempt: 3,
      max_attempts: 3,
      attempts: [{ no: 3, result: running ? 'running' : 'conflicts_left', ended_at: '2020-01-01T00:00:00Z' }],
    },
  }
}

export function mergeAutoRead(status: 'running' | 'exhausted' = 'running', attemptId = 'a'): Reply {
  return apiFake.ok(mergeAutoBody(status, attemptId))
}

export function mergeAutoState(status: 'running' | 'exhausted'): CardMergeState {
  return toCardMergeState(mergeAutoBody(status), 'f', 'n')
}

export interface MergeAutoOpenHarness {
  /** The cards the opener looks at; replace the list to change what it sees. */
  candidates: Ref<MergeAutoCandidate[]>
  /** Called with (flowId, nodeKey) each time the opener opens a window. */
  open: ReturnType<typeof vi.fn>
  /** Ends the opener's scope, as leaving the Designer does. */
  dispose(): void
  /** The merge state reads the opener sent, in order. */
  reads(): number
  /** Wait until the reads and their answers reached the opener. */
  settled(): Promise<void>
}

/** Start the opener on one candidate; `replies` answer its merge reads one after another (the last repeats). */
export async function mergeAutoOpenHarness(...replies: ReplyInput[]): Promise<MergeAutoOpenHarness> {
  apiFake.on(`GET ${READ_PATH}`, ...replies)
  return startHarness()
}

/** Exercise the composable's overlapping reads independently of transport GET coalescing. */
export async function mergeAutoOpenWithReads(...replies: Promise<CardMergeState>[]): Promise<MergeAutoOpenHarness> {
  const read = vi.fn(() => replies.shift()!)
  return startHarness(read)
}

async function startHarness(read?: (flowId: string, nodeKey: string) => Promise<CardMergeState>): Promise<MergeAutoOpenHarness> {
  const candidates = ref<MergeAutoCandidate[]>([mergeAutoCandidate()])
  const open = vi.fn()
  const scope = effectScope()
  onTestFinished(() => scope.stop())
  const reader = read && vi.fn(read)
  scope.run(() => useMergeAutoOpen({ candidates: () => candidates.value, open, read: reader, now: () => Date.parse('2026-01-01') }))
  const harness: MergeAutoOpenHarness = {
    candidates,
    open,
    dispose: () => scope.stop(),
    reads: () => reader ? reader.mock.calls.length : apiFake.requests.filter((request) => request.method === 'GET' && request.path === READ_PATH).length,
    settled: () => settle(3),
  }
  await harness.settled()
  return harness
}
