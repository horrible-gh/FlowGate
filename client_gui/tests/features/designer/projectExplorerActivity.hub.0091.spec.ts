/**
 * F91-19: the mobile tree's marks on the real project event hub (projectEvents.ts) over a fake EventSource.
 * Real ProjectExplorer, project store and hub; only `@shared/api` and the browser's EventSource are replaced.
 * - The first read runs before the stream opens; the server hears no event until then, so the open reads once more
 *   (a change in between would be lost otherwise) — also when the tree joins a stream another subscriber opened.
 * - Joining a stream already open needs no second read.
 * - `online` on an open stream reads once (the hub's resync); while the stream reconnects it still reads at once.
 */
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { subscribeProjectEvents } from '@/features/project/projectEvents'

const getRequest = vi.hoisted(() => vi.fn())
vi.mock('@shared/api', () => ({
  getRequest,
  postRequest: vi.fn(),
  extractApiErrorMessage: (_error: unknown, fallback: string) => fallback,
}))

import { ProjectExplorer } from '@/features/designer'

registerAppMessages(i18n)

class FakeEventSource {
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSED = 2
  static all: FakeEventSource[] = []
  readyState = FakeEventSource.CONNECTING
  closed = false
  private listeners = new Map<string, Array<(event: Event) => void>>()

  readonly url: string

  constructor(url: string) {
    this.url = url
    FakeEventSource.all.push(this)
  }

  addEventListener(type: string, listener: (event: Event) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener])
  }

  close() {
    this.closed = true
    this.readyState = FakeEventSource.CLOSED
  }

  emit(type: string, data?: unknown) {
    if (type === 'open') this.readyState = FakeEventSource.OPEN
    const event = Object.assign(new Event(type), { data: data === undefined ? undefined : JSON.stringify(data) })
    for (const listener of this.listeners.get(type) ?? []) listener(event)
  }

  /** The browser lost the stream and retries it itself (same URL). */
  drop() {
    this.readyState = FakeEventSource.CONNECTING
    this.emit('error')
  }
}

function n(partial: Record<string, unknown>) {
  return { type_code: null, number: null, filename: null, has_md: false, md_path: null, ...partial }
}

const NODES = [
  n({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' }),
  n({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI' }),
  n({ id: 'p.ui.0001', parent_id: 'module:p:ui', node_type: 'group', label: 'Designer', number: '0001' }),
  n({ id: 'p.ui.0010', parent_id: 'module:p:ui', node_type: 'group', label: 'Quiet', number: '0010' }),
]

const ACTIVITY = '/api/v1/ai-invoke/project-activity'
let activity: () => Promise<unknown>
let wrapper: VueWrapper<any> | null = null
const stops: Array<() => void> = []

async function mountTree() {
  wrapper = mount(ProjectExplorer, { props: { projectId: 'p', activityMarks: true }, attachTo: document.body, global: { plugins: [i18n] } })
  await flushPromises()
  await wrapper.find('[data-test="project-explorer-group"] .explorer-row').trigger('click')
  await flushPromises()
  return wrapper
}

const stream = () => {
  const open = FakeEventSource.all.filter((es) => !es.closed && new URL(es.url).searchParams.get('project') === 'p')
  expect(open).toHaveLength(1)
  return open[0]
}
const activityCalls = () => getRequest.mock.calls.filter(([url]) => url === ACTIVITY).length
const answer = (flows: unknown[]) => Promise.resolve({ data: { ok: true, flows } })
const RUNNING = [{ group_id: 'p.ui.0001', run_status: 'running', chat_running: false }]
const runOf = (w: VueWrapper<any>) =>
  w.find('[data-test="project-explorer-flow"][data-row-id="p.ui.0001"] [data-test="project-explorer-flow-run"]')

beforeEach(() => {
  setActivePinia(createPinia())
  localStorage.clear()
  FakeEventSource.all = []
  vi.stubGlobal('EventSource', FakeEventSource)
  sessionStorage.setItem('fg_access_token', 'jwt-1')
  getRequest.mockReset()
  activity = () => answer([])
  getRequest.mockImplementation((url: string) => (url === ACTIVITY ? activity() : Promise.resolve({ data: { data: { nodes: NODES } } })))
  i18n.global.locale.value = 'ko'
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  for (const stop of stops.splice(0)) stop()
  vi.unstubAllGlobals()
  sessionStorage.clear()
})

describe('ProjectExplorer — Flow activity marks on the project event hub (F91-19)', () => {
  it('a delayed first open reads again: a run started between the first read and the open is shown', async () => {
    const w = await mountTree()
    expect(activityCalls()).toBe(1)
    expect(runOf(w).exists()).toBe(false)

    // The run starts before the server hears the stream: no event will tell of it.
    activity = () => answer(RUNNING)
    stream().emit('open')
    await flushPromises()
    expect(activityCalls()).toBe(2)
    expect(runOf(w).attributes('data-run-status')).toBe('running')

    // Later events still drive the marks, and the open is not read a third time.
    activity = () => answer([])
    stream().emit('graph_run_status_changed', { payload: {}, group_id: 'p.ui.0001' })
    await flushPromises()
    expect(activityCalls()).toBe(3)
    expect(runOf(w).exists()).toBe(false)
  })

  it('an open that comes while the first read is still in flight reads once more after it', async () => {
    let release!: (value: unknown) => void
    activity = () => new Promise((resolve) => { release = resolve })
    const w = mount(ProjectExplorer, { props: { projectId: 'p', activityMarks: true }, attachTo: document.body, global: { plugins: [i18n] } })
    wrapper = w
    await flushPromises()
    expect(activityCalls()).toBe(1)

    stream().emit('open')
    activity = () => answer(RUNNING)
    // That first read answers with the state from before the open: one more read follows it.
    release({ data: { ok: true, flows: [] } })
    await flushPromises()
    expect(activityCalls()).toBe(2)
    await w.find('[data-test="project-explorer-group"] .explorer-row').trigger('click')
    await flushPromises()
    expect(runOf(w).attributes('data-run-status')).toBe('running')
  })

  it('joining a stream another subscriber is still connecting: its first open reads again', async () => {
    const other = vi.fn()
    stops.push(subscribeProjectEvents('p', { events: ['group_view_refresh'], event() {}, resync: other }))
    const w = await mountTree()
    expect(FakeEventSource.all).toHaveLength(1) // the stream is shared, not opened twice
    activity = () => answer(RUNNING)
    stream().emit('open')
    await flushPromises()
    expect(activityCalls()).toBe(2)
    expect(runOf(w).attributes('data-run-status')).toBe('running')
    // The other subscriber's first open stays as before: no resync.
    expect(other).not.toHaveBeenCalled()
  })

  it('joining a stream already open reads once: nothing is missed, so no second read', async () => {
    stops.push(subscribeProjectEvents('p', { events: ['group_view_refresh'], event() {} }))
    stream().emit('open')
    await mountTree()
    expect(activityCalls()).toBe(1)
    await flushPromises()
    expect(activityCalls()).toBe(1)
  })

  it('online on an open stream reads once; while the stream reconnects it reads at once and again on the reopen', async () => {
    const w = await mountTree()
    stream().emit('open')
    await flushPromises()
    const opened = activityCalls()

    window.dispatchEvent(new Event('online'))
    await flushPromises()
    expect(activityCalls() - opened).toBe(1)

    const dropped = stream()
    dropped.drop()
    activity = () => answer(RUNNING)
    window.dispatchEvent(new Event('online'))
    await flushPromises()
    expect(activityCalls() - opened).toBe(2)
    expect(runOf(w).attributes('data-run-status')).toBe('running')
    // The hub replaced the retrying stream; its open resyncs what it missed.
    expect(dropped.closed).toBe(true)
    stream().emit('open')
    await flushPromises()
    expect(activityCalls() - opened).toBe(3)
  })
})
