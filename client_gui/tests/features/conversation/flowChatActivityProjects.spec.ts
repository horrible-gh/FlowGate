import { beforeEach, describe, expect, it, onTestFinished } from 'vitest'
import { defineComponent } from 'vue'
import { useFlowChatActivity } from '@/features/conversation/flowChatActivity'
import { eventSourceFake } from '@testkit/browser/eventSourceFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type Reply, type RouteHandle } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'

const flowsOf = (project: string, count: number) => Array.from({ length: count }, (_, index) => `${project}.m.${String(index + 1).padStart(4, '0')}`)
const FLOWS = [...flowsOf('p', 6), ...flowsOf('q', 5)]
const P_FLOW = 'p.m.0001'
const Q_FLOW = 'q.m.0001'

/** The activity answer in which a chat runs in the given Flows and in no other. */
const chatting = (...flows: string[]): Reply =>
  apiFake.ok({ ok: true, flows: flows.map((id) => ({ group_id: id, run_status: null, chat_running: true })) })

/** What the server answers to the next read of each project. */
let served: Record<string, Reply>
let activity: RouteHandle
let active: RouteHandle

/** The projects read since the last call, sorted. */
function newReads(): string[] {
  return activity.requests.splice(0).map((request) => request.query.project_id!).sort()
}

/** Eleven Flows of two projects are open and both event streams are connected. */
async function watchFlows() {
  const events = eventSourceFake()
  let states!: ReturnType<typeof useFlowChatActivity>
  const { wrapper } = await mountApp(defineComponent({
    setup() {
      states = useFlowChatActivity(() => ['p', 'q'], () => FLOWS)
      return () => null
    },
  }))
  onTestFinished(() => wrapper.unmount())
  await settle()
  const streamOf = (project: string) =>
    events.connections.find((stream) => !stream.closed && new URL(stream.url).searchParams.get('project') === project)!
  streamOf('p').open()
  streamOf('q').open()
  await settle()
  return { states, streamOf }
}

beforeEach(() => {
  served = { p: chatting(), q: chatting() }
  activity = apiFake.on('GET /api/v1/ai-invoke/project-activity', (request) => served[request.query.project_id!]!)
  active = apiFake.on('GET /api/v1/ai-invoke/active', apiFake.ok({ active: false }))
})

describe('the chat activity of Flows in two projects', () => {
  it('reads each project once for eleven Flows and never one Flow', async () => {
    served = { p: chatting(P_FLOW), q: chatting(Q_FLOW) }
    const { states } = await watchFlows()
    expect(newReads()).toEqual(['p', 'q'])
    expect(active.requests).toHaveLength(0)
    expect(FLOWS.filter((id) => states.value[id])).toEqual([P_FLOW, Q_FLOW])
  })

  it.each(['focus', 'online'])('reads each project once for one %s while the event streams are open', async (signal) => {
    await watchFlows()
    newReads()
    window.dispatchEvent(new Event(signal))
    await settle(3)
    expect(newReads()).toEqual(['p', 'q'])
    expect(active.requests).toHaveLength(0)
  })

  it('keeps the marks of a project whose read failed and updates the other project', async () => {
    served = { p: chatting(P_FLOW), q: chatting(Q_FLOW) }
    const { states } = await watchFlows()
    newReads()
    served = { p: serverError(), q: chatting('q.m.0002') }
    window.dispatchEvent(new Event('focus'))
    await settle(3)
    expect(newReads()).toEqual(['p', 'q'])
    expect(FLOWS.filter((id) => states.value[id])).toEqual([P_FLOW, 'q.m.0002'])
  })

  it('reads once more when a run ends during a read so that no running mark stays', async () => {
    served.p = chatting(P_FLOW)
    const { states, streamOf } = await watchFlows()
    newReads()
    const held = apiFake.hold()
    served.p = held.reply
    streamOf('p').emit({ group_id: P_FLOW, payload: {} }, { event: 'ai_invoke_started' })
    await settle()
    expect(newReads()).toEqual(['p'])

    served.p = chatting()
    streamOf('p').emit({ group_id: P_FLOW, payload: {} }, { event: 'ai_invoke_finished' })
    await settle()
    expect(newReads()).toEqual([]) // the read under way is not doubled
    held.release(chatting(P_FLOW)) // it still saw the run
    await settle(3)
    expect(newReads()).toEqual(['p'])
    expect(states.value[P_FLOW]).toBe(false)
  })
})
