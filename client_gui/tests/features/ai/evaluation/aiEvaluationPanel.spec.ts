import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import AiEvaluationDetailModal from '@/features/ai/evaluation/AiEvaluationDetailModal.vue'
import AiEvaluationPanel from '@/features/ai/evaluation/AiEvaluationPanel.vue'
import AiEvaluationStartModal from '@/features/ai/evaluation/AiEvaluationStartModal.vue'
import type { AiEvaluation, AiEvaluationGroup, AiEvaluationSet, ProviderItem } from '@/features/ai/types'

// A judge AI scores a target AI on a Scratch task. Evaluations are listed by task.

const GROUPS = '/api/v1/ai-evaluations/groups'
const DETAIL = 'GET /api/v1/ai-evaluations/:id'
const SETS = '/api/v1/ai-evaluation-sets'

const providers: ProviderItem[] = [
  { id: 'p1', name: 'Claude Sonnet 5', exec_type: 'cli', kind: 'claude', enabled: true },
  { id: 'p2', name: 'OpenAI GPT-4.1', exec_type: 'api', kind: 'openai', enabled: true },
]

function evaluation(overrides: Partial<AiEvaluation>): AiEvaluation {
  return {
    evaluation_id: 'ev-1',
    target: { provider_id: 'p1', provider_name: 'Claude Sonnet 5' },
    judge: { provider_id: 'p2', provider_name: 'OpenAI GPT-4.1' },
    lifecycle: 'completed',
    task: { title: 'Refactor task', summary: null },
    total_score: 86,
    final_score: 86,
    human_review: null,
    evaluation_set: null,
    review_summary: null,
    scores: [],
    created_at: '2026-09-30T00:00:00Z',
    ...overrides,
  }
}

const docsSet: AiEvaluationSet = {
  set_id: 's1', name: 'Docs set', instruction: 'Write the docs', constraints: [],
  sample_files: null, criteria: null, revision: 1, fixed: false,
}

function adhocGroup(item: AiEvaluation): AiEvaluationGroup {
  return { kind: 'adhoc', set: null, title: item.task.title, latest_at: item.created_at, evaluations: [item] }
}

function setGroup(set: AiEvaluationSet, items: AiEvaluation[]): AiEvaluationGroup {
  return { kind: 'set', set, title: set.name, latest_at: items[0].created_at, evaluations: items }
}

const groups: AiEvaluationGroup[] = [
  adhocGroup(evaluation({})),
  adhocGroup(evaluation({
    evaluation_id: 'ev-failed', lifecycle: 'failed', total_score: null, final_score: null,
    failure_stage: 'running', reason_code: 'timeout',
  })),
  setGroup(docsSet, [evaluation({
    evaluation_id: 'ev-other', target: { provider_id: 'p2', provider_name: 'OpenAI GPT-4.1' },
    task: { title: null, summary: null }, evaluation_set: { set_id: 's1', name: 'Docs set', revision: 1 },
    total_score: 52, final_score: 52,
  })]),
]

// The first page has a next cursor, a search answers with the docs group only, and the second page is the last.
function groupsReply(request: RecordedRequest) {
  if (request.query.q) return apiFake.ok({ items: [groups[2]], next_cursor: null })
  if (request.query.cursor) return apiFake.ok({ items: [adhocGroup(evaluation({ evaluation_id: 'ev-page-2' }))], next_cursor: null })
  return apiFake.ok({ items: groups, next_cursor: 'cursor-2' })
}

function requestsTo(route: string): RecordedRequest[] {
  return apiFake.requests.filter((request) => `${request.method} ${request.path}` === route)
}

async function mountPanel(list: ProviderItem[] = providers, locale: 'ko' | 'en' | 'ja' = 'ko') {
  const { wrapper } = await mountApp(AiEvaluationPanel, { props: { providers: list }, locale, stubs: { teleport: true } })
  await settle(2)
  return wrapper
}

// Opens every group and returns the evaluation rows (head rows excluded).
async function expandAll(wrapper: Awaited<ReturnType<typeof mountPanel>>) {
  for (const head of wrapper.findAll('.group-head')) await head.trigger('click')
  return wrapper.findAll('.eval-row:not(.eval-row--head)')
}

describe('AiEvaluationPanel (judge-scored task evaluations)', () => {
  beforeEach(() => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    serveSeededUserRefresh()
    apiFake.on(DETAIL, apiFake.ok(evaluation({ evaluation_id: 'ev-new', lifecycle: 'running' })))
    apiFake.on(`GET ${SETS}`, apiFake.ok({ items: [] }))
    apiFake.on(`GET ${GROUPS}`, groupsReply)
  })

  afterEach(() => {
    setCurrentUserWithCaps(null)
  })

  it('lists evaluations by task with the score or an honest state', async () => {
    const wrapper = await mountPanel()

    const [firstRequest] = requestsTo(`GET ${GROUPS}`)
    expect(firstRequest.query.limit).toBe('20')
    expect(firstRequest.query).not.toHaveProperty('cursor')
    const heads = wrapper.findAll('.group-head')
    expect(heads).toHaveLength(3)
    expect(heads[0].text()).toContain('Refactor task')
    // The task name stands for the task.
    expect(heads[2].text()).toContain('Docs set')

    const rows = await expandAll(wrapper)
    expect(rows).toHaveLength(3)

    expect(rows[0].text()).toContain('Claude Sonnet 5')
    expect(rows[0].find('.score').text()).toBe('8.6')

    // A failed run shows its state and reason, never a score.
    expect(rows[1].find('.score').text()).toBe('—')
    expect(rows[1].text()).toContain('실패')
    expect(rows[1].find('.failure-line').text()).toContain('시간 초과')

    expect(rows[2].text()).toContain('OpenAI GPT-4.1')
    expect(rows[2].find('.score').text()).toBe('5.2')
  })

  it('searches the groups on the server', async () => {
    const wrapper = await mountPanel()
    const clock = fakeClock()

    await wrapper.find('.detail-search input').setValue('docs')
    // The search waits out its debounce, which the panel keeps inline (no exported constant).
    await clock.advance(1000)
    await settle(2)
    clock.restore()

    const last = requestsTo(`GET ${GROUPS}`).at(-1)!
    expect(last.query).toMatchObject({ limit: '20', q: 'docs' })
    expect(last.query).not.toHaveProperty('cursor')
    const heads = wrapper.findAll('.group-head')
    expect(heads).toHaveLength(1)
    expect(heads[0].text()).toContain('Docs set')
  })

  it('loads the next page with the cursor', async () => {
    const wrapper = await mountPanel()

    const more = wrapper.find('.load-more button')
    expect(more.exists()).toBe(true)
    await more.trigger('click')
    await settle(2)

    const pages = requestsTo(`GET ${GROUPS}`)
    expect(pages.at(-1)!.query.cursor).toBe('cursor-2')
    expect(wrapper.findAll('.group-head')).toHaveLength(4)
    expect(wrapper.find('.load-more').exists()).toBe(false)
  })

  it('opens the new-evaluation modal and closes it when every target started', async () => {
    apiFake.on('POST /api/v1/ai-evaluations/batch', apiFake.ok({
      started: [evaluation({ evaluation_id: 'ev-new', lifecycle: 'running' })],
      failed: [],
    }))
    const wrapper = await mountPanel()

    await wrapper.find('.detail-actions .ui-btn--primary').trigger('click')
    await settle(2)
    const modal = wrapper.findComponent(AiEvaluationStartModal)
    expect(modal.props('open')).toBe(true)
    expect(modal.props('mode')).toBe('new')
    expect(requestsTo(`GET ${SETS}`)).toHaveLength(1)

    // The judge is the first AI (p1); the only remaining choice is the target p2.
    await wrapper.find('.target-list input[type="checkbox"]').setValue(true)
    await wrapper.find('.dialog-actions .ui-btn--primary').trigger('click')
    await waitUntil(() => requestsTo(`GET ${GROUPS}`).length === 2)
    await settle(2)

    expect(requestsTo('POST /api/v1/ai-evaluations/batch')[0].body).toMatchObject({
      target_provider_ids: ['p2'],
      judge_provider_id: 'p1',
    })
    expect(modal.props('open')).toBe(false)
    expect(wrapper.emitted('changed')).toBeTruthy()
  })

  it('hands the AI list to the new-evaluation modal', async () => {
    const wrapper = await mountPanel([providers[0]])

    await wrapper.find('.detail-actions .ui-btn--primary').trigger('click')
    await settle(2)
    expect(wrapper.findComponent(AiEvaluationStartModal).props('providers')).toEqual([providers[0]])
  })

  it('shows results read-only to a non-administrator', async () => {
    setCurrentUserWithCaps({ username: 'member', email: null, isAdmin: false })
    serveSeededUserRefresh()
    apiFake.on(`GET ${GROUPS}`, apiFake.ok({
      items: [adhocGroup(evaluation({ evaluation_id: 'ev-running', lifecycle: 'running', total_score: null, final_score: null }))],
      next_cursor: null,
    }))
    const wrapper = await mountPanel()

    expect(wrapper.find('.detail-actions').exists()).toBe(false)
    expect(wrapper.find('.group-head .row-actions').exists()).toBe(false)
    expect(await expandAll(wrapper)).toHaveLength(1)
    expect(wrapper.find('.action-btn--danger').exists()).toBe(false)
  })
})

// evaluation dates follow the app's language, not the browser's default (jsdom's here), and an
// open list / detail re-renders on a language switch; the stored timestamp is not changed.
describe('evaluation dates follow the app language', () => {
  const STAMP = '2026-09-30T00:00:00Z'
  const shown = (locale: string) => new Date(STAMP).toLocaleString(locale)

  beforeEach(() => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    serveSeededUserRefresh()
    apiFake.on(DETAIL, apiFake.ok(evaluation({ started_at: STAMP, finished_at: null })))
    apiFake.on(`GET ${SETS}`, apiFake.ok({ items: [] }))
    apiFake.on(`GET ${GROUPS}`, apiFake.ok({ items: [adhocGroup(evaluation({ created_at: STAMP }))], next_cursor: null }))
  })

  afterEach(() => {
    setCurrentUserWithCaps(null)
    i18n.global.locale.value = 'ko'
  })

  it('the list uses the app language and changes with it', async () => {
    expect(shown('ja')).not.toBe(shown('en'))
    const wrapper = await mountPanel(providers, 'ja')
    expect(wrapper.find('.date-cell').text()).toBe(shown('ja'))
    i18n.global.locale.value = 'en'
    await settle(2)
    expect(wrapper.find('.date-cell').text()).toBe(shown('en'))
    expect(requestsTo(`GET ${GROUPS}`)).toHaveLength(1)
  })

  it('the open detail uses the app language and changes with it', async () => {
    const { wrapper } = await mountApp(AiEvaluationDetailModal, {
      props: { open: true, evaluationId: 'ev-1' },
      locale: 'ja',
      stubs: { teleport: true },
    })
    await waitUntil(() => wrapper.find('.meta').exists())
    const meta = () => wrapper.find('.meta').text()
    expect(meta()).toContain(shown('ja'))
    i18n.global.locale.value = 'ko'
    await settle(2)
    expect(meta()).toContain(shown('ko'))
    expect(meta()).not.toContain(shown('ja'))
  })
})
