/**
 * The mobile tree's marks on the real project event hub over a fake event source.
 * - The first read runs before the stream opens; the server hears no event until then, so the open reads once more
 *   (a change in between would be lost otherwise) — also when the tree joins a stream another subscriber opened.
 * - Joining a stream already open needs no second read.
 * - `online` on an open stream reads once (the hub's resync); while the stream reconnects it still reads at once.
 */
import { describe, expect, it, onTestFinished, vi } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { subscribeProjectEvents } from '@/features/project/projectEvents'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { eventSourceFake } from '@testkit/browser/eventSourceFake'
import {
  mountExplorer, rawNode, serveTree,
} from '@testkit/seed/features/project/explorer/explorerTree'
import { settle } from '@testkit/time/settle'

const NODES = [
  rawNode({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' }),
  rawNode({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI' }),
  rawNode({ id: 'p.ui.0001', parent_id: 'module:p:ui', node_type: 'group', label: 'Designer', number: '0001' }),
  rawNode({ id: 'p.ui.0010', parent_id: 'module:p:ui', node_type: 'group', label: 'Quiet', number: '0010' }),
]

const ACTIVITY = '/api/v1/ai-invoke/project-activity'
const answer = (flows: unknown[]): Reply => apiFake.ok({ ok: true, flows })
const RUNNING = [{ group_id: 'p.ui.0001', run_status: 'running', chat_running: false }]

/** What the server answers to the next activity read; each test sets its own. */
let activity: () => Reply

/** A fake event source and the fake server reads; the token the stream carries is set. */
function serve() {
  activity = () => answer([])
  sessionStorage.setItem('fg_access_token', 'jwt-1')
  serveTree(NODES)
  apiFake.on(`GET ${ACTIVITY}`, () => activity())
  return eventSourceFake()
}

const mountTree = async () => {
  const w = await mountExplorer({ projectId: 'p', activityMarks: true })
  await w.find('[data-test="project-explorer-group"] .explorer-row').trigger('click')
  await settle(3)
  return w
}

const activityCalls = () => apiFake.requests.filter((request) => request.path === ACTIVITY).length
const runOf = (w: VueWrapper) =>
  w.find('[data-test="project-explorer-flow"][data-row-id="p.ui.0001"] [data-test="project-explorer-flow-run"]')

describe('ProjectExplorer — Flow activity marks on the project event hub', () => {
  it('a delayed first open reads again: a run started between the first read and the open is shown', async () => {
    const events = serve()
    const stream = () => events.connections.filter((es) => !es.closed && new URL(es.url).searchParams.get('project') === 'p')[0]
    const w = await mountTree()
    expect(activityCalls()).toBe(1)
    expect(runOf(w).exists()).toBe(false)

    // The run starts before the server hears the stream: no event will tell of it.
    activity = () => answer(RUNNING)
    stream().open()
    await settle(3)
    expect(activityCalls()).toBe(2)
    expect(runOf(w).attributes('data-run-status')).toBe('running')

    // Later events still drive the marks, and the open is not read a third time.
    activity = () => answer([])
    stream().emit({ payload: {}, group_id: 'p.ui.0001' }, { event: 'graph_run_status_changed' })
    await settle(3)
    expect(activityCalls()).toBe(3)
    expect(runOf(w).exists()).toBe(false)
  })

  it('an open that comes while the first read is still in flight reads once more after it', async () => {
    const events = serve()
    const first = apiFake.hold()
    activity = () => first.reply
    const w = await mountExplorer({ projectId: 'p', activityMarks: true })
    expect(activityCalls()).toBe(1)

    events.latest().open()
    activity = () => answer(RUNNING)
    // That first read answers with the state from before the open: one more read follows it.
    first.release(answer([]))
    await settle(3)
    expect(activityCalls()).toBe(2)
    await w.find('[data-test="project-explorer-group"] .explorer-row').trigger('click')
    await settle(3)
    expect(runOf(w).attributes('data-run-status')).toBe('running')
  })

  it('joining a stream another subscriber is still connecting: its first open reads again', async () => {
    const events = serve()
    const other = vi.fn()
    onTestFinished(subscribeProjectEvents('p', { events: ['group_view_refresh'], event() {}, resync: other }))
    const w = await mountTree()
    expect(events.connections).toHaveLength(1) // the stream is shared, not opened twice
    activity = () => answer(RUNNING)
    events.latest().open()
    await settle(3)
    expect(activityCalls()).toBe(2)
    expect(runOf(w).attributes('data-run-status')).toBe('running')
    // The other subscriber's first open stays as before: no resync.
    expect(other).not.toHaveBeenCalled()
  })

  it('joining a stream already open reads once: nothing is missed, so no second read', async () => {
    const events = serve()
    onTestFinished(subscribeProjectEvents('p', { events: ['group_view_refresh'], event() {} }))
    events.latest().open()
    await mountTree()
    expect(activityCalls()).toBe(1)
    await settle(3)
    expect(activityCalls()).toBe(1)
  })

  it('online on an open stream reads once; while the stream reconnects it reads at once and again on the reopen', async () => {
    const events = serve()
    const stream = () => events.connections.filter((es) => !es.closed && new URL(es.url).searchParams.get('project') === 'p')[0]
    const w = await mountTree()
    stream().open()
    await settle(3)
    const opened = activityCalls()

    window.dispatchEvent(new Event('online'))
    await settle(3)
    expect(activityCalls() - opened).toBe(1)

    const dropped = stream()
    dropped.fail()
    activity = () => answer(RUNNING)
    window.dispatchEvent(new Event('online'))
    await settle(3)
    expect(activityCalls() - opened).toBe(2)
    expect(runOf(w).attributes('data-run-status')).toBe('running')
    // The hub replaced the retrying stream; its open resyncs what it missed.
    expect(dropped.closed).toBe(true)
    stream().open()
    await settle(3)
    expect(activityCalls() - opened).toBe(3)
  })
})
