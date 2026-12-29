import { nextTick } from 'vue'
import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { useMobileContext } from '@/app/mobile/mobileContext'
import MoreNotifications from '@/app/mobile/panes/more/MoreNotifications.vue'
import { useProjectStore } from '@/features/project'
import { closeAllQnaWindows, qnaWindowDocuments } from '@/features/qna/useQnaWindows'
import { eventSourceFake, type EventSourceFake } from '@testkit/browser/eventSourceFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { finishedAiRun, liveRun } from '@testkit/seed/features/notifications/notificationReplies'
import { serveQuestionDocument } from '@testkit/seed/features/notifications/questionReplies'
import { TREE, treeBody } from '@testkit/seed/features/project/storeFixtures'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const ctx = useMobileContext()
const NAMES: Record<string, string> = { p: 'Alpha', q: 'Beta' }
const PROJECT_IDS = Object.keys(NAMES)
const ROWS = { run: '[data-test="notification-run"]', ai: '[data-test="notification-ai"]', question: '[data-test="notification-question"]' } as const

/** The first Flow of each project carries one run, one AI result and one open question. */
const place = (pid: string) => ({ project_id: pid, project_name: NAMES[pid] })
const runOf = (pid: string, flow = '1') => ({ ...liveRun, ...place(pid), run_id: `run-${pid}-${flow}`, group_id: `${pid}.m.${flow}`, flow_title: `${NAMES[pid]} Flow ${flow}` })
const aiRunOf = (pid: string) => ({ ...finishedAiRun, ...place(pid), run_id: `done-${pid}`, doc_ref: `${pid}.m.1.0002-TR`, doc_title: `${NAMES[pid]} report` })
const questionOf = (pid: string) => ({ ...place(pid), doc_id: `${pid}.m.1.0001-T`, seq: 7, title: `${NAMES[pid]} question`, type_code: 'T', flow_title: `${NAMES[pid]} Flow 1` })
const treeOf = (pid: string, ...flows: string[]) => apiFake.ok(treeBody([
  { id: `project:${pid}`, parent_id: null, node_type: 'project', label: NAMES[pid] },
  { id: `module:${pid}:m`, parent_id: `project:${pid}`, node_type: 'module', label: 'm' },
  ...flows.map((flow) => ({ id: `${pid}.m.${flow}`, parent_id: `module:${pid}:m`, node_type: 'group', label: `${NAMES[pid]} Flow ${flow}` })),
]))
const treeProject = (request: RecordedRequest) => request.path.split('/')[4]!

function serveAccount(trees: Record<string, () => Reply> = {}) {
  apiFake.on('GET /api/v1/ai-invoke/active-all', apiFake.ok({ runs: PROJECT_IDS.map((pid) => runOf(pid)), paused: [] }))
  apiFake.on('GET /api/v1/notifications', apiFake.ok({ ai_invoke_runs: { items: PROJECT_IDS.map(aiRunOf), total: 2, has_more: false, limit: 50 }, degraded_sections: [] }))
  apiFake.on('GET /api/v1/q', apiFake.ok({ items: PROJECT_IDS.map(questionOf) }))
  const route = apiFake.on(TREE, (request) => (trees[treeProject(request)] ?? (() => treeOf(treeProject(request), '1')))())
  return { treeReads: (pid: string) => route.requests.filter((request) => treeProject(request) === pid).length }
}

/** Opens the screen, with `openProject` as the open project when it is given. */
async function openScreen(openProject?: string): Promise<VueWrapper> {
  const { wrapper } = await mountApp(MoreNotifications)
  if (openProject) useProjectStore().restoreCurrentProject(openProject)
  await settle(3)
  return wrapper
}
const showQuestions = (w: VueWrapper) => w.get('[data-tab="questions"]').trigger('click')
/** The second line of each row. */
const metas = (w: VueWrapper, rows: string) => w.findAll(`${rows} .mnoti-meta`).map((line) => line.text())
const disabled = (w: VueWrapper, rows: string) => w.findAll(rows).map((row) => row.attributes('disabled') !== undefined)

let streams: EventSourceFake
beforeEach(() => {
  sessionStorage.setItem('fg_access_token', 'jwt-1')
  streams = eventSourceFake()
  ctx.keepFlowOf(null)
  ctx.showHome()
  closeAllQnaWindows()
})

describe('mobile notifications of the account', () => {
  it('lists the runs, AI results and questions of every project, each with its project name first', async () => {
    serveAccount()
    const w = await openScreen('p')

    expect(metas(w, ROWS.run)).toEqual([expect.stringMatching(/^Alpha · 실행 중/), expect.stringMatching(/^Beta · 실행 중/)])
    expect(metas(w, ROWS.ai)).toEqual(['Alpha · Saved', 'Beta · Saved'])
    expect(w.get('[data-test="notification-tab-count"]').text()).toBe('2')
    await showQuestions(w)
    expect(metas(w, ROWS.question)).toEqual([expect.stringMatching(/^Alpha · .+ · Alpha Flow 1$/), expect.stringMatching(/^Beta · .+ · Beta Flow 1$/)])
    expect(w.findAll(`${ROWS.question} b`).map((name) => name.text())).toEqual(['Alpha', 'Beta'])
  })

  it('shows the body of an untitled question and the title of a titled one', async () => {
    serveAccount()
    apiFake.on('GET /api/v1/q', apiFake.ok({ items: [{ ...questionOf('p'), title: null, body: 'Which branch?' }, { ...questionOf('q'), body: null }] }))
    const w = await openScreen('p')
    await showQuestions(w)

    expect(w.findAll(`${ROWS.question} .mnoti-title`).map((line) => line.text())).toEqual(['Q7 Which branch?', 'Q7 Beta question'])
  })

  it.each(['run', 'ai', 'question'] as const)('opens the Flow of a %s row in the project of the row', async (kind) => {
    serveAccount()
    const w = await openScreen('p')
    if (kind === 'question') await showQuestions(w)

    await w.findAll(ROWS[kind])[1]!.trigger('click')

    expect(ctx.state.flow).toEqual({ projectId: 'q', moduleId: 'module:q:m', flowId: 'q.m.1', flowName: 'Beta Flow 1' })
    expect(ctx.state.tab).toBe('chat')
    expect(useProjectStore().currentProjectId).toBe('q')
  })

  it('answers a question of another project in the project of the question', async () => {
    serveAccount()
    serveQuestionDocument()
    const w = await openScreen('p')
    await showQuestions(w)

    await w.findAll('[data-test="notification-answer"]')[1]!.trigger('click')
    await settle(2)

    expect(qnaWindowDocuments.value.map(({ target }) => target)).toMatchObject([{ projectId: 'q', flowId: 'q.m.1', docId: 'q.m.1.0001-T' }])
    expect(qnaWindowDocuments.value[0]!.flow).toEqual({ flowName: 'Beta Flow 1', projectName: 'Beta' })
  })

  it('lists and opens the rows with no project open, without an event stream', async () => {
    serveAccount()
    const w = await openScreen()

    expect(w.findAll(ROWS.run)).toHaveLength(2)
    expect(w.findAll(ROWS.ai)).toHaveLength(2)
    expect(streams.connections).toHaveLength(0)
    await w.findAll(ROWS.run)[0]!.trigger('click')
    expect(ctx.state.flow).toMatchObject({ projectId: 'p', flowId: 'p.m.1' })
  })

  it('keeps the rows when the open project changes and follows the events of that project only', async () => {
    serveAccount()
    const w = await openScreen('p')

    useProjectStore().restoreCurrentProject('q')
    await nextTick()

    expect(w.findAll(ROWS.run)).toHaveLength(2)
    expect(w.findAll(ROWS.ai)).toHaveLength(2)
    expect(streams.connections.map((stream) => stream.closed)).toEqual([true, false])
  })
})

describe('mobile notification Flow trees', () => {
  it('shows every row when the tree of one project cannot be read, and tries that tree again after 30 seconds', async () => {
    const clock = fakeClock()
    let fails = true
    const { treeReads } = serveAccount({ q: () => (fails ? serverError() : treeOf('q', '1')) })
    const w = await openScreen('p')

    expect(metas(w, ROWS.run)).toHaveLength(2)
    expect(metas(w, ROWS.ai)).toEqual(['Alpha · Saved', 'Beta · Saved'])
    expect(w.find('[role="alert"]').exists()).toBe(false)
    expect(disabled(w, ROWS.run)).toEqual([false, true])

    const reads = treeReads('q')
    await clock.advance(20_000)
    expect(treeReads('q')).toBe(reads)
    fails = false
    await clock.advance(15_000)
    await settle(2)
    expect(treeReads('q')).toBe(reads + 1)
    expect(disabled(w, ROWS.run)).toEqual([false, false])
  })

  it('reads the tree of a project with an unknown Flow again at most every 30 seconds, and no other tree', async () => {
    const clock = fakeClock()
    const { treeReads } = serveAccount()
    const w = await openScreen('p')
    expect([treeReads('p'), treeReads('q')]).toEqual([1, 1])

    apiFake.on('GET /api/v1/ai-invoke/active-all', apiFake.ok({ runs: [runOf('p'), runOf('q', '2')], paused: [] }))
    await clock.advance(5000)
    await settle(2)
    expect(disabled(w, ROWS.run)).toEqual([false, true])
    expect([treeReads('p'), treeReads('q')]).toEqual([1, 2])
    await clock.advance(25_000)
    expect([treeReads('p'), treeReads('q')]).toEqual([1, 2])
    await clock.advance(5000)
    await settle(2)
    expect([treeReads('p'), treeReads('q')]).toEqual([1, 3])
  })
})
