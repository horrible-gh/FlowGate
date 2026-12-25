/** The run / chat marks of several open Projects in one tree: each open root reads, follows and keeps its own. */
import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { beginChatActivity } from '@/features/conversation/flowChatActivity'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import {
  mountExplorer, rawNode, TREE_ROUTE, treeBody,
} from '@testkit/seed/features/project/explorer/explorerTree'
import { settle } from '@testkit/time/settle'

const NAMES: Record<string, string> = { p: 'Alpha', q: 'Beta' }
const nodesOf = (pid: string) => [
  rawNode({ id: `project:${pid}`, parent_id: null, node_type: 'project', label: NAMES[pid] }),
  rawNode({ id: `module:${pid}:ui`, parent_id: `project:${pid}`, node_type: 'module', label: 'ui', title: 'UI' }),
  rawNode({ id: `${pid}.ui.0001`, parent_id: `module:${pid}:ui`, node_type: 'group', label: 'Designer', number: '0001' }),
  rawNode({ id: `${pid}.ui.0002`, parent_id: `module:${pid}:ui`, node_type: 'group', label: 'Canvas', number: '0002' }),
  rawNode({ id: `${pid}.ui.0010`, parent_id: `module:${pid}:ui`, node_type: 'group', label: 'Quiet', number: '0010' }),
]

const ACTIVITY = '/api/v1/ai-invoke/project-activity'
const answer = (flows: unknown[]): Reply => apiFake.ok({ ok: true, flows })
const flow = (id: string, run: string | null, chat = false) => ({ group_id: id, run_status: run, chat_running: chat })

/** What the server answers to the next activity read of each Project; a test replaces them. */
let activity: Record<string, () => Reply>
let stream: ProjectEventFrames

beforeEach(() => {
  stream = projectEventFrames()
  activity = {
    p: () => answer([flow('p.ui.0001', 'running', true), flow('p.ui.0002', 'paused')]),
    q: () => answer([flow('q.ui.0002', 'stopping')]),
  }
  apiFake.on(TREE_ROUTE, (request) => apiFake.ok(treeBody(nodesOf(request.path.split('/')[4]!))))
  apiFake.on(`GET ${ACTIVITY}`, (request) => activity[request.query.project_id!]!())
})

const node = (w: VueWrapper, id: string) => w.find(`[data-row-id="${id}"]`)
const press = async (w: VueWrapper, id: string) => {
  await node(w, id).find('.explorer-row').trigger('click')
  await settle(3)
}
const runOf = (w: VueWrapper, id: string) => {
  const mark = node(w, id).find('[data-test="project-explorer-flow-run"]')
  return mark.exists() ? mark.attributes('data-run-status') : null
}
const hasChat = (w: VueWrapper, id: string) => node(w, id).find('[data-test="project-explorer-flow-chat"]').exists()

/** The Projects of the activity reads sent since the last call, in order. */
let seen = 0
const newReads = (): string[] => {
  const all = apiFake.requests.filter((request) => request.path === ACTIVITY).map((request) => request.query.project_id!)
  const fresh = all.slice(seen)
  seen = all.length
  return fresh
}
const connectionsOf = (pid: string) =>
  stream.connections().filter((connection) => new URL(connection.url).searchParams.get('project') === pid)
const emitTo = async (pid: string, type: string) => {
  connectionsOf(pid).forEach((connection) => connection.emit({ payload: {} }, { event: type }))
  await settle(3)
}

/** Mount the tree with these open Projects, open the Group of each and let every stream open. */
async function mountRoots(projectIds: string[] = ['p', 'q']): Promise<VueWrapper> {
  seen = 0
  const w = await mountExplorer({ projectId: 'p', projectIds, activityMarks: true })
  for (const pid of projectIds) await press(w, `module:${pid}:ui`)
  stream.open()
  await settle(3)
  return w
}

describe('ProjectExplorer — Flow activity marks of several open Projects', () => {
  it('each root reads its own Project and draws its own marks', async () => {
    const w = await mountExplorer({ projectId: 'p', projectIds: ['p', 'q'], activityMarks: true })
    seen = 0
    expect(newReads().sort()).toEqual(['p', 'q'])
    await press(w, 'module:p:ui')
    await press(w, 'module:q:ui')
    expect([runOf(w, 'p.ui.0001'), runOf(w, 'p.ui.0002'), runOf(w, 'q.ui.0002')]).toEqual(['running', 'paused', 'stopping'])
    expect([hasChat(w, 'p.ui.0001'), hasChat(w, 'p.ui.0002'), hasChat(w, 'q.ui.0002')]).toEqual([true, false, false])
    const parts = Array.from(node(w, 'q.ui.0002').find('.explorer-row').element.children).map((el) => el.className)
    expect(parts.slice(-2)).toEqual(['row-activity', 'row-menu'])
  })

  it('a Flow with nothing going on has no marks', async () => {
    const w = await mountRoots()
    for (const id of ['p.ui.0010', 'q.ui.0001', 'q.ui.0010']) {
      expect(node(w, id).exists()).toBe(true)
      expect(node(w, id).find('[data-test="project-explorer-flow-activity"]').exists()).toBe(false)
    }
  })

  it('an event of one Project reads that Project only and changes its marks', async () => {
    const w = await mountRoots()
    newReads()
    activity.q = () => answer([flow('q.ui.0001', 'running')])
    await emitTo('q', 'graph_run_status_changed')
    expect(newReads()).toEqual(['q'])
    expect([runOf(w, 'q.ui.0001'), runOf(w, 'q.ui.0002')]).toEqual(['running', null])
    expect([runOf(w, 'p.ui.0001'), runOf(w, 'p.ui.0002')]).toEqual(['running', 'paused'])
  })

  it('a folded root neither reads nor listens; opened again it reads anew and never shows its old marks', async () => {
    const w = await mountRoots()
    newReads()
    await press(w, 'project:q')
    expect(connectionsOf('q')).toHaveLength(0)
    await emitTo('p', 'ai_invoke_started')
    expect(newReads()).toEqual(['p'])

    const held = apiFake.hold()
    activity.q = () => held.reply
    await press(w, 'project:q')
    expect(newReads()).toEqual(['q'])
    expect(stream.listened(connectionsOf('q')[0]!, 'graph_run_status_changed')).toBe(1)
    expect(runOf(w, 'q.ui.0002')).toBeNull()
    held.release(answer([flow('q.ui.0002', 'running')]))
    await settle(3)
    expect(runOf(w, 'q.ui.0002')).toBe('running')
  })

  it('a closed Project stops listening, and its late answer changes nothing, not even once it is open again', async () => {
    const w = await mountRoots()
    const late = apiFake.hold()
    activity.p = () => late.reply
    await emitTo('p', 'graph_run_status_changed')
    await w.setProps({ projectId: 'q', projectIds: ['q'] })
    await settle(3)
    expect(connectionsOf('p')).toHaveLength(0)
    late.release(answer([flow('p.ui.0001', 'paused'), flow('q.ui.0002', 'paused')]))
    await settle(3)
    expect(runOf(w, 'q.ui.0002')).toBe('stopping')

    const held = apiFake.hold()
    activity.p = () => held.reply
    newReads()
    await w.setProps({ projectIds: ['q', 'p'] })
    await settle(3)
    expect(newReads()).toEqual(['p'])
    expect(node(w, 'p.ui.0001').exists()).toBe(true)
    expect(runOf(w, 'p.ui.0001')).toBeNull()
    held.release(answer([flow('p.ui.0001', 'running')]))
    await settle(3)
    expect([runOf(w, 'p.ui.0001'), runOf(w, 'q.ui.0002')]).toEqual(['running', 'stopping'])
  })

  it('a failed read of one Project keeps its marks and leaves the other Project following', async () => {
    const w = await mountRoots()
    activity.p = () => serverError('down')
    activity.q = () => answer([flow('q.ui.0002', 'running')])
    await emitTo('p', 'graph_run_status_changed')
    await emitTo('q', 'graph_run_status_changed')
    expect([runOf(w, 'p.ui.0001'), runOf(w, 'p.ui.0002')]).toEqual(['running', 'paused'])
    expect(runOf(w, 'q.ui.0002')).toBe('running')
  })

  it('switching the active tab to another Project keeps every mark and reads nothing', async () => {
    const w = await mountRoots()
    newReads()
    await w.setProps({ projectId: 'q' })
    await settle(3)
    expect(newReads()).toEqual([])
    expect([runOf(w, 'p.ui.0001'), runOf(w, 'q.ui.0002')]).toEqual(['running', 'stopping'])
  })

  it('a searched tree has the marks too, also in a folded root that the search opens', async () => {
    const w = await mountRoots()
    await press(w, 'project:q')
    newReads()
    await w.find('[data-test="project-explorer-search"]').setValue('Canvas')
    await settle(3)
    expect(newReads()).toEqual(['q'])
    expect(node(w, 'p.ui.0001').exists()).toBe(false)
    expect([runOf(w, 'p.ui.0002'), runOf(w, 'q.ui.0002')]).toEqual(['paused', 'stopping'])
  })

  it('a chat being sent shows at once and reads only the Project of its Flow, at its start and its end', async () => {
    const w = await mountRoots()
    newReads()
    const finish = beginChatActivity('q.ui.0010')
    await settle(3)
    expect(hasChat(w, 'q.ui.0010')).toBe(true)
    expect(newReads()).toEqual(['q'])
    finish()
    await settle(3)
    expect(hasChat(w, 'q.ui.0010')).toBe(false)
    expect(newReads()).toEqual(['q'])
  })

  it('a marked row says its marks in its accessible name, also with one open Project; its tooltip stays the name', async () => {
    const w = await mountRoots(['p'])
    const names = ['p.ui.0001', 'p.ui.0002', 'p.ui.0010'].map((id) => node(w, id).attributes('aria-label'))
    expect(names).toEqual(['F1 Designer, 실행 중, 채팅 AI 응답 중', 'F2 Canvas, 일시정지', 'F10 Quiet'])
    const tooltips = ['p.ui.0001', 'p.ui.0002', 'p.ui.0010'].map((id) => node(w, id).find('.explorer-row').attributes('title'))
    expect(tooltips).toEqual(['F1 Designer', 'F2 Canvas', 'F10 Quiet'])
  })

  it('online reads each Project once: an open stream by its resync, a reconnecting one at once', async () => {
    await mountRoots()
    connectionsOf('q')[0]!.fail()
    newReads()
    window.dispatchEvent(new Event('online'))
    await settle(3)
    expect(newReads().sort()).toEqual(['p', 'q'])
  })
})
