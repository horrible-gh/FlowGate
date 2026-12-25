/** The project tree's run / chat marks (the explorer's activityMarks), driven through the project event stream. */
import { describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { beginChatActivity } from '@/features/conversation/flowChatActivity'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import {
  listenedNames, mountExplorer, rawNode, serveTree,
} from '@testkit/seed/features/project/explorer/explorerTree'
import { settle } from '@testkit/time/settle'

const NODES = [
  rawNode({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' }),
  rawNode({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI' }),
  rawNode({ id: 'p.ui.0001', parent_id: 'module:p:ui', node_type: 'group', label: 'Designer', number: '0001' }),
  rawNode({ id: 'p.ui.0002', parent_id: 'module:p:ui', node_type: 'group', label: 'Canvas', number: '0002' }),
  rawNode({ id: 'p.ui.0010', parent_id: 'module:p:ui', node_type: 'group', label: 'Quiet', number: '0010' }),
]

const ACTIVITY = '/api/v1/ai-invoke/project-activity'
const answer = (flows: unknown[]): Reply => apiFake.ok({ ok: true, flows })

/** What the server answers to the next activity read; a test replaces it. */
let activity: () => Reply

/** Serve the tree and the activity read, mount the explorer and open its first Group. */
async function mountTree(props: Record<string, unknown>) {
  activity = () => answer([
    { group_id: 'p.ui.0001', run_status: 'running', chat_running: true },
    { group_id: 'p.ui.0002', run_status: 'paused', chat_running: false },
  ])
  serveTree(NODES)
  apiFake.on(`GET ${ACTIVITY}`, () => activity())
  const w = await mountExplorer({ projectId: 'p', ...props })
  await w.find('[data-test="project-explorer-group"] .explorer-row').trigger('click')
  await settle(3)
  return w
}

const flowRow = (w: VueWrapper, id: string) => w.find(`[data-test="project-explorer-flow"][data-row-id="${id}"]`)
const activityRequests = () => apiFake.requests.filter((request) => request.path === ACTIVITY)

describe('ProjectExplorer — Flow activity marks', () => {
  it('draws the run mark then the chat bubble ahead of the row menu button, after the number and the name', async () => {
    const w = await mountTree({ activityMarks: true })
    expect(activityRequests().map((request) => request.query)).toEqual([{ project_id: 'p' }])
    const row = flowRow(w, 'p.ui.0001').find('.explorer-row')
    const parts = row.element.children
    const classes = Array.from(parts).map((el) => el.className)
    expect(classes.indexOf('row-number')).toBeLessThan(classes.indexOf('row-label'))
    expect(classes.slice(-2)).toEqual(['row-activity', 'row-menu'])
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
    const stream = projectEventFrames()
    const w = await mountTree({ activityMarks: true })
    stream.open()
    await settle(3)
    expect(stream.listened(stream.connections()[0], 'graph_run_status_changed')).toBe(1)
    activity = () => answer([{ group_id: 'p.ui.0001', run_status: 'stopping', chat_running: false }])
    stream.emit('graph_run_status_changed', { groupId: 'p.ui.0001' })
    await settle(3)
    expect(flowRow(w, 'p.ui.0001').find('[data-test="project-explorer-flow-run"]').attributes('data-run-status')).toBe('stopping')
    expect(flowRow(w, 'p.ui.0001').find('[data-test="project-explorer-flow-chat"]').exists()).toBe(false)
    expect(flowRow(w, 'p.ui.0002').find('[data-test="project-explorer-flow-activity"]').exists()).toBe(false)

    activity = () => serverError('down')
    stream.reconnect()
    await settle(3)
    expect(flowRow(w, 'p.ui.0001').find('[data-test="project-explorer-flow-run"]').attributes('data-run-status')).toBe('stopping')

    const before = activityRequests().length
    activity = () => answer([])
    stream.emit('ai_invoke_started')
    stream.emit('ai_invoke_finished')
    stream.emit('ai_invoke_finished')
    await settle(3)
    expect(activityRequests().length - before).toBe(2)
    expect(w.find('[data-test="project-explorer-flow-activity"]').exists()).toBe(false)
  })

  it('counts a chat being sent at once, like the tab', async () => {
    const w = await mountTree({ activityMarks: true })
    activity = () => answer([])
    const finish = beginChatActivity('p.ui.0010')
    await settle(3)
    expect(flowRow(w, 'p.ui.0010').find('[data-test="project-explorer-flow-chat"]').exists()).toBe(true)
    finish()
    await settle(3)
    expect(flowRow(w, 'p.ui.0010').find('[data-test="project-explorer-flow-chat"]').exists()).toBe(false)
  })

  it('one Project: a marked row is still named by its number and name only', async () => {
    const w = await mountTree({ activityMarks: true })
    for (const [id, name] of [['p.ui.0001', 'F1 Designer'], ['p.ui.0002', 'F2 Canvas']]) {
      const row = flowRow(w, id)
      expect(row.find('[data-test="project-explorer-flow-activity"]').exists()).toBe(true)
      expect(row.attributes('aria-label')).toBe(name)
      expect(row.find('.explorer-row').attributes('title')).toBe(name)
    }
  })

  it('one Project: a folded root still reads once per event and shows the new mark when opened again', async () => {
    const stream = projectEventFrames()
    const w = await mountTree({ activityMarks: true })
    stream.open()
    await settle(3)
    const root = () => w.find('[data-test="project-explorer-project"] .explorer-row')
    await root().trigger('click')
    await settle(3)
    expect(flowRow(w, 'p.ui.0001').exists()).toBe(false)

    const before = activityRequests().length
    activity = () => answer([{ group_id: 'p.ui.0001', run_status: 'stopping', chat_running: false }])
    stream.emit('graph_run_status_changed', { groupId: 'p.ui.0001' })
    await settle(3)
    expect(activityRequests().length - before).toBe(1)

    await root().trigger('click')
    await settle(3)
    expect(activityRequests().length - before).toBe(1)
    expect(flowRow(w, 'p.ui.0001').find('[data-test="project-explorer-flow-run"]').attributes('data-run-status')).toBe('stopping')
  })

  it('one Project: a chat of another Project starting and ending reads once each', async () => {
    await mountTree({ activityMarks: true })
    const before = activityRequests().length
    const finish = beginChatActivity('q.ui.0001')
    await settle(3)
    expect(activityRequests().length - before).toBe(1)
    finish()
    await settle(3)
    expect(activityRequests().length - before).toBe(2)
    expect(activityRequests().every((request) => request.query.project_id === 'p')).toBe(true)
  })

  it('off (the default): no activity read, no activity subscription, no marks', async () => {
    const stream = projectEventFrames()
    const w = await mountTree({})
    expect(activityRequests()).toHaveLength(0)
    expect(stream.connections().flatMap(listenedNames)).not.toContain('graph_run_status_changed')
    expect(w.find('[data-test="project-explorer-flow-activity"]').exists()).toBe(false)
  })
})
