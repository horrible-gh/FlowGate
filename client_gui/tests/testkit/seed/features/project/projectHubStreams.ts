// Frames, recorded subscriptions and failed streams for the project event hub specs.
import { vi } from 'vitest'
import { FakeEventSource } from '@testkit/browser/eventSourceFake'
import type { ProjectEventFrame, ProjectEventSubscription } from '@/features/project/projectEvents'

/** One server frame as the project stream sends it (the JSON data of an SSE message). */
export function serverFrame(
  type: string,
  payload: Record<string, unknown> = {},
  groupId: string | null = null,
  docId: string | null = null,
) {
  return {
    event_type: type,
    payload,
    timestamp: '2026-10-09T15:00:00+09:00',
    project: 'flowgate',
    group_id: groupId,
    doc_id: docId,
  }
}

/** A subscription that keeps the frames it hears and counts its resyncs. */
export function recordingSubscription(events: readonly string[]) {
  const frames: ProjectEventFrame[] = []
  const resync = vi.fn()
  const subscription: ProjectEventSubscription = {
    events,
    event: (frame) => {
      frames.push(frame)
    },
    resync,
  }
  return { frames, resync, subscription }
}

/** The browser gives a stream up (closed, not retried), so the hub has to open a new one itself. */
export function giveUp(connection: FakeEventSource): void {
  connection.readyState = FakeEventSource.CLOSED
  connection.emit('', { event: 'error' })
}
