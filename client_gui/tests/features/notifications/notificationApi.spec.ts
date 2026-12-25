import { describe, expect, it } from 'vitest'
import { fetchAccountNotificationFeed, fetchFlowActivity, normalizeActiveRuns } from '@/features/notifications/notificationApi'
import { apiFake } from '@testkit/network/apiFake'
import { activeRunsBody, finishedAiRun, liveRun } from '@testkit/seed/features/notifications/notificationReplies'

describe('normalizeActiveRuns', () => {
  it('normalizes live and paused contracts without restoring finished cards and keeps chain progress', () => {
    const rows = normalizeActiveRuns({
      runs: [{ ...liveRun, chain_id: 'chain', chain_docs_target: 9, chain_docs_reached: 5 }],
      paused: [...activeRunsBody.paused, { group_id: 'p.m.1' }],
    })
    expect(rows).toHaveLength(2)
    expect(rows[0]).toMatchObject({ target: 9, reached: 5, phase: 'running', provider: 'Provider' })
    expect(rows[1]).toMatchObject({ phase: 'paused', runId: null, reached: 1 })
    expect(normalizeActiveRuns({ runs: [{ ...liveRun, status: 'finished' }, {}] })).toEqual([])
  })

  it('reads the project and Flow names of live and paused runs, null when the server gave none', () => {
    const names = { project_id: 'p', project_name: 'Alpha', flow_title: 'First Flow' }
    const rows = normalizeActiveRuns({ runs: [{ ...liveRun, ...names }], paused: [{ ...activeRunsBody.paused[0], project_id: 'p', project_name: null, flow_title: null }] })
    expect(rows[0]).toMatchObject({ projectId: 'p', projectName: 'Alpha', flowTitle: 'First Flow' })
    expect(rows[1]).toMatchObject({ projectId: 'p', projectName: null, flowTitle: null })
  })
})

describe('fetchAccountNotificationFeed', () => {
  it.each([{}, { background: true }])('reads the finished runs of the account without naming a project (%o)', async (options) => {
    const feed = { ok: true, ai_invoke_runs: { limit: 50, total: 1, has_more: false, items: [{ ...finishedAiRun, project_id: 'p', project_name: 'Alpha' }] }, degraded_sections: [] }
    const route = apiFake.on('GET /api/v1/notifications', apiFake.ok(feed))

    await expect(fetchAccountNotificationFeed(options)).resolves.toEqual(feed)

    expect(route.requests.map((request) => request.query)).toEqual([{ limit: '50' }])
  })
})

describe('fetchFlowActivity', () => {
  it('reads every readable project without a project id, and one project with it', async () => {
    const names = { project_id: 'p', project_name: 'Alpha', flow_title: 'First Flow' }
    const route = apiFake.on('GET /api/v1/ai-invoke/flow-activity', apiFake.ok({ ok: true,
      flows: [{ group_id: 'p.m.1', ai_runs: 1, ...names }],
      runs: [{ run_id: 'r', group_id: 'p.m.1', kind: 'qa_answer', card_name: 'Card', ...names }] }))

    const all = await fetchFlowActivity(null)
    await fetchFlowActivity('p', { background: true })

    expect(route.requests.map((request) => request.query)).toEqual([{}, { project_id: 'p' }])
    const place = { flowId: 'p.m.1', projectId: 'p', projectName: 'Alpha', flowTitle: 'First Flow' }
    expect(all.flows).toEqual([{ ...place, aiRuns: 1 }])
    expect(all.responders).toMatchObject([{ ...place, responderRunId: 'r', cardName: 'Card' }])
  })
})
