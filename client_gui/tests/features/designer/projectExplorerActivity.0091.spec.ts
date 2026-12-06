/**
 * F91-19: the mobile project tree's run / chat marks (ProjectExplorer `activityMarks`).
 * Real ProjectExplorer and project store; only `@shared/api` and the project event hub's subscribe are replaced.
 */
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { beginChatActivity } from '@/features/conversation/flowChatActivity'

interface Subscription {
  events: readonly string[]
  event: (frame: unknown) => void
  resync?: () => void
  released: boolean
}

const hub = vi.hoisted(() => ({ subs: [] as Subscription[] }))

vi.mock('@/features/project/projectEvents', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  subscribeProjectEvents: vi.fn((_projectId: string, sub: Omit<Subscription, 'released'>) => {
    const entry: Subscription = { ...sub, events: [...sub.events], released: false }
    hub.subs.push(entry)
    return () => { entry.released = true }
  }),
}))

const getRequest = vi.hoisted(() => vi.fn())
vi.mock('@shared/api', () => ({
  getRequest,
  postRequest: vi.fn(),
  extractApiErrorMessage: (_error: unknown, fallback: string) => fallback,
}))

import { ProjectExplorer } from '@/features/designer'

registerAppMessages(i18n)

function n(partial: Record<string, unknown>) {
  return { type_code: null, number: null, filename: null, has_md: false, md_path: null, ...partial }
}

const NODES = [
  n({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' }),
  n({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI' }),
  n({ id: 'p.ui.0001', parent_id: 'module:p:ui', node_type: 'group', label: 'Designer', number: '0001' }),
  n({ id: 'p.ui.0002', parent_id: 'module:p:ui', node_type: 'group', label: 'Canvas', number: '0002' }),
  n({ id: 'p.ui.0010', parent_id: 'module:p:ui', node_type: 'group', label: 'Quiet', number: '0010' }),
]

const ACTIVITY = '/api/v1/ai-invoke/project-activity'
let activity: () => Promise<unknown>

let wrapper: VueWrapper<any> | null = null

async function mountTree(props: Record<string, unknown>) {
  wrapper = mount(ProjectExplorer, { props: { projectId: 'p', ...props }, attachTo: document.body, global: { plugins: [i18n] } })
  await flushPromises()
  await wrapper.find('[data-test="project-explorer-group"] .explorer-row').trigger('click')
  await flushPromises()
  return wrapper
}

const flowRow = (w: VueWrapper<any>, id: string) => w.find(`[data-test="project-explorer-flow"][data-row-id="${id}"]`)
const activityCalls = () => getRequest.mock.calls.filter(([url]) => url === ACTIVITY)
const liveActivitySubs = () => hub.subs.filter((s) => !s.released && s.events.includes('graph_run_status_changed'))
const answer = (flows: unknown[]) => Promise.resolve({ data: { ok: true, flows } })

beforeEach(() => {
  setActivePinia(createPinia())
  localStorage.clear()
  hub.subs.length = 0
  getRequest.mockReset()
  activity = () => answer([
    { group_id: 'p.ui.0001', run_status: 'running', chat_running: true },
    { group_id: 'p.ui.0002', run_status: 'paused', chat_running: false },
  ])
  getRequest.mockImplementation((url: string) => (url === ACTIVITY ? activity() : Promise.resolve({ data: { data: { nodes: NODES } } })))
  i18n.global.locale.value = 'ko'
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

describe('ProjectExplorer — Flow activity marks (F91-19)', () => {
  it('draws the run mark then the chat bubble at the line end, after the number and the name', async () => {
    const w = await mountTree({ activityMarks: true })
    expect(activityCalls()).toEqual([[ACTIVITY, { project_id: 'p' }]])
    const row = flowRow(w, 'p.ui.0001').find('.explorer-row')
    const parts = row.element.children
    const classes = Array.from(parts).map((el) => el.className)
    expect(classes.indexOf('row-number')).toBeLessThan(classes.indexOf('row-label'))
    expect(classes[classes.length - 1]).toBe('row-activity')
    const marks = row.find('[data-test="project-explorer-flow-activity"]')
    expect(Array.from(marks.element.children).map((el) => el.getAttribute('data-test')))
      .toEqual(['project-explorer-flow-run', 'project-explorer-flow-chat'])
    expect(marks.find('[data-test="project-explorer-flow-run"]').attributes('data-run-status')).toBe('running')
    expect(flowRow(w, 'p.ui.0002').find('[data-test="project-explorer-flow-run"]').attributes('data-run-status')).toBe('paused')
    expect(flowRow(w, 'p.ui.0002').find('[data-test="project-explorer-flow-chat"]').exists()).toBe(false)
    expect(flowRow(w, 'p.ui.0010').find('[data-test="project-explorer-flow-activity"]').exists()).toBe(false)
    // The number column is the same on a line with and without marks.
    expect(flowRow(w, 'p.ui.0010').find('.row-number').attributes('style')).toBe(flowRow(w, 'p.ui.0001').find('.row-number').attributes('style'))
  })

  it('follows the events, keeps the marks on a failed read and folds a burst into one more read', async () => {
    const w = await mountTree({ activityMarks: true })
    expect(liveActivitySubs()).toHaveLength(1)
    activity = () => answer([{ group_id: 'p.ui.0001', run_status: 'stopping', chat_running: false }])
    liveActivitySubs()[0].event({ type: 'graph_run_status_changed', payload: {}, groupId: 'p.ui.0001', docId: null })
    await flushPromises()
    expect(flowRow(w, 'p.ui.0001').find('[data-test="project-explorer-flow-run"]').attributes('data-run-status')).toBe('stopping')
    expect(flowRow(w, 'p.ui.0001').find('[data-test="project-explorer-flow-chat"]').exists()).toBe(false)
    expect(flowRow(w, 'p.ui.0002').find('[data-test="project-explorer-flow-activity"]').exists()).toBe(false)

    activity = () => Promise.reject(new Error('down'))
    liveActivitySubs()[0].resync?.()
    await flushPromises()
    expect(flowRow(w, 'p.ui.0001').find('[data-test="project-explorer-flow-run"]').attributes('data-run-status')).toBe('stopping')

    const before = activityCalls().length
    activity = () => answer([])
    const sub = liveActivitySubs()[0]
    sub.event({ type: 'ai_invoke_started', payload: {}, groupId: null, docId: null })
    sub.event({ type: 'ai_invoke_finished', payload: {}, groupId: null, docId: null })
    sub.event({ type: 'ai_invoke_finished', payload: {}, groupId: null, docId: null })
    await flushPromises()
    expect(activityCalls().length - before).toBe(2)
    expect(w.find('[data-test="project-explorer-flow-activity"]').exists()).toBe(false)
  })

  it('counts a chat being sent at once, like the tab', async () => {
    activity = () => answer([])
    const w = await mountTree({ activityMarks: true })
    const finish = beginChatActivity('p.ui.0010')
    await flushPromises()
    expect(flowRow(w, 'p.ui.0010').find('[data-test="project-explorer-flow-chat"]').exists()).toBe(true)
    finish()
    await flushPromises()
    expect(flowRow(w, 'p.ui.0010').find('[data-test="project-explorer-flow-chat"]').exists()).toBe(false)
  })

  it('off (the PC Designer): no activity read, no activity subscription, no marks', async () => {
    const w = await mountTree({})
    expect(activityCalls()).toHaveLength(0)
    expect(liveActivitySubs()).toHaveLength(0)
    expect(w.find('[data-test="project-explorer-flow-activity"]').exists()).toBe(false)
  })
})
