import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { reactive } from 'vue'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { eventSourceFake, type EventSourceFake } from '@testkit/browser/eventSourceFake'
import { apiFake } from '@testkit/network/apiFake'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { DOCK_FLOW, mountRightDock, prepareRightDock } from '@testkit/seed/features/designer/shell/rightDockScreen'

const COUNTS_ROUTE = 'GET /api/v1/attachment-requests/counts'
const OTHER_FLOW = { groupId: 'flowgate.main.0043', name: 'Other' }

const counted = (total: number) => apiFake.ok({ total, by_node: {} })
const frame = (groupId: string, docId: string | null = null) => ({ group_id: groupId, doc_id: docId, payload: {} })
const pendingOf = (wrapper: VueWrapper) => wrapper.get('[data-test="conversation-panel"]').attributes('data-pending')

let clock: FakeClock
let streams: EventSourceFake

beforeEach(() => {
  prepareRightDock()
  clock = fakeClock()
  streams = eventSourceFake()
})

describe('right Dock waiting-request count', () => {
  it('passes the count of the open Flow to the Conversation and follows an event of another chat of that Flow', async () => {
    const counts = apiFake.on(COUNTS_ROUTE, counted(2), counted(3))
    const { wrapper } = await mountRightDock('conversation')
    await settle()
    expect(counts.requests.map((request) => request.query)).toEqual([{ flow_id: DOCK_FLOW.groupId }])
    expect(pendingOf(wrapper)).toBe('2')

    streams.latest().emit(frame(DOCK_FLOW.groupId, `${DOCK_FLOW.groupId}.0007-CH`), { event: 'attachment_request_updated' })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle()
    expect(pendingOf(wrapper)).toBe('3')
  })

  it('shows the count of the Flow it switched to, not the previous one', async () => {
    const counts = apiFake.on(COUNTS_ROUTE, counted(2), counted(0))
    const target = reactive<Record<string, unknown>>({ activeFlow: DOCK_FLOW })
    const { wrapper } = await mountRightDock('conversation', target)
    await settle()
    expect(pendingOf(wrapper)).toBe('2')

    target.activeFlow = OTHER_FLOW
    await settle()
    expect(counts.requests.at(-1)!.query).toEqual({ flow_id: OTHER_FLOW.groupId })
    expect(pendingOf(wrapper)).toBe('0')
  })

  it('reads nothing before the Conversation was shown and without a work target', async () => {
    const counts = apiFake.on(COUNTS_ROUTE, counted(1))
    const { wrapper } = await mountRightDock('palette')
    await settle()
    expect(counts.requests).toHaveLength(0)
    wrapper.unmount()

    await mountRightDock('conversation', { unselected: true })
    await settle()
    expect(counts.requests).toHaveLength(0)
  })
})
