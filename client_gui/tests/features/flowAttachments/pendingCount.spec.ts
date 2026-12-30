import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h, nextTick, ref } from 'vue'
import { useFlowAttachmentPending } from '@/features/flowAttachments/pendingCount'
import { PROJECT_STREAM_RETRY_MS } from '@/features/project/projectEvents'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { eventSourceFake, type EventSourceFake } from '@testkit/browser/eventSourceFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { unprocessable } from '@testkit/network/httpErrors'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const COUNTS_ROUTE = 'GET /api/v1/attachment-requests/counts'
const EVENT = 'attachment_request_updated'

const counted = (total: number, byNode: Record<string, number> = {}) => apiFake.ok({ total, by_node: byNode })
const frame = (groupId: string | null, docId: string | null = null) => ({ group_id: groupId, doc_id: docId, payload: {} })

const flow = ref<string | null>('p.m.0001')
const Probe = defineComponent({
  setup() {
    const pending = useFlowAttachmentPending(() => (flow.value ? { projectId: 'p', flowId: flow.value } : null))
    return () => h('span', { 'data-test': 'pending' }, String(pending.value))
  },
})

let clock: FakeClock
let streams: EventSourceFake

beforeEach(() => {
  clock = fakeClock()
  streams = eventSourceFake()
  flow.value = 'p.m.0001'
})

async function mountProbe() {
  const { wrapper } = await mountApp(Probe)
  await settle()
  return wrapper
}
const shown = (wrapper: Awaited<ReturnType<typeof mountProbe>>) => wrapper.get('[data-test="pending"]').text()
const send = (groupId: string | null, docId: string | null = null) => streams.latest().emit(frame(groupId, docId), { event: EVENT })
const afterCoalescing = async () => {
  await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
  await settle()
}

describe('useFlowAttachmentPending', () => {
  it('reads the Flow-level total of the counts route whatever chat or card the requests belong to', async () => {
    const counts = apiFake.on(COUNTS_ROUTE, counted(5, { n1: 2, n2: 3 }))
    const wrapper = await mountProbe()
    expect(counts.requests.map((request) => request.query)).toEqual([{ flow_id: 'p.m.0001' }])
    expect(shown(wrapper)).toBe('5')
  })

  it('reads again after an attachment request event of the Flow from any chat or card, and a burst of events is one read', async () => {
    const counts = apiFake.on(COUNTS_ROUTE, counted(1), counted(2))
    const wrapper = await mountProbe()
    expect(shown(wrapper)).toBe('1')
    send('p.m.0001', 'p.m.0001.0009-CH')
    send('p.m.0001')
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS - 1)
    await settle()
    expect(counts.requests).toHaveLength(1)
    await afterCoalescing()
    expect(counts.requests).toHaveLength(2)
    expect(shown(wrapper)).toBe('2')
  })

  it('ignores the events of another Flow', async () => {
    const counts = apiFake.on(COUNTS_ROUTE, counted(1))
    await mountProbe()
    send('p.m.0002')
    await afterCoalescing()
    expect(counts.requests).toHaveLength(1)
  })

  it('reads again after the event stream reconnects', async () => {
    apiFake.on(COUNTS_ROUTE, counted(1), counted(4))
    const wrapper = await mountProbe()
    streams.latest().open()
    streams.latest().fail()
    await clock.advance(PROJECT_STREAM_RETRY_MS)
    await settle()
    streams.latest().open()
    await afterCoalescing()
    expect(shown(wrapper)).toBe('4')
  })

  it('keeps the number on screen when a read fails, and a later read recovers it', async () => {
    apiFake.on(COUNTS_ROUTE, counted(3), unprocessable('offline'), counted(2))
    const wrapper = await mountProbe()
    send('p.m.0001')
    await afterCoalescing()
    expect(shown(wrapper)).toBe('3')
    send('p.m.0001')
    await afterCoalescing()
    expect(shown(wrapper)).toBe('2')
  })

  it('starts another Flow from zero and drops a read that was answered after the Flow changed', async () => {
    const late = apiFake.hold()
    apiFake.on(COUNTS_ROUTE, counted(6), late.reply, counted(1))
    const wrapper = await mountProbe()
    expect(shown(wrapper)).toBe('6')
    send('p.m.0001')
    // The slow read of the first Flow is in flight.
    await afterCoalescing()
    flow.value = 'p.m.0002'
    await nextTick()
    expect(shown(wrapper)).toBe('0')
    await settle()
    expect(shown(wrapper)).toBe('1')
    late.release(counted(9))
    await settle()
    expect(shown(wrapper)).toBe('1')
  })

  it('reads nothing and shows zero while there is no Flow', async () => {
    const counts = apiFake.on(COUNTS_ROUTE, counted(1))
    flow.value = null
    const wrapper = await mountProbe()
    expect(counts.requests).toHaveLength(0)
    expect(shown(wrapper)).toBe('0')
  })

  it('unsubscribes with its component so the project stream is closed', async () => {
    apiFake.on(COUNTS_ROUTE, counted(0))
    const wrapper = await mountProbe()
    expect(streams.latest().closed).toBe(false)
    wrapper.unmount()
    expect(streams.latest().closed).toBe(true)
  })
})
