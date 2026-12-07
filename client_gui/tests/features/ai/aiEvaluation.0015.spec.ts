import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUserWithCaps as setCurrentUser } from '../../helpers/capabilities'
import AiEvaluationDetailModal from '@/features/ai/evaluation/AiEvaluationDetailModal.vue'
import AiEvaluationPanel from '@/features/ai/evaluation/AiEvaluationPanel.vue'
import AiEvaluationStartModal from '@/features/ai/evaluation/AiEvaluationStartModal.vue'
import * as api from '@/features/ai/api'
import type { AiEvaluation, AiEvaluationGroup, AiEvaluationSet, ProviderItem } from '@/features/ai/types'

registerAppMessages(i18n)

// AI 평가 (flowgate.v02.0017): a judge AI scores a target AI on a Scratch task. The 0015
// per-project "current evaluation" card and suitable/unsuitable verdict were retired.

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

const mounted: { unmount: () => void }[] = []

async function mountPanel(list: ProviderItem[] = providers) {
  const wrapper = mount(AiEvaluationPanel, { props: { providers: list }, attachTo: document.body, global: { plugins: [i18n] } })
  mounted.push(wrapper)
  await flushPromises()
  return wrapper
}

// Opens every group and returns the evaluation rows (head rows excluded).
async function expandAll(wrapper: Awaited<ReturnType<typeof mountPanel>>) {
  for (const head of wrapper.findAll('.group-head')) await head.trigger('click')
  return wrapper.findAll('.eval-row:not(.eval-row--head)')
}

describe('AiEvaluationPanel (0015 T0003, judge-scored since 0017)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    i18n.global.locale.value = 'ko'
    setCurrentUser({ username: 'admin', email: null, isAdmin: true })
    vi.spyOn(api, 'fetchEvaluationGroups').mockResolvedValue({ items: groups, next_cursor: 'cursor-2' })
    vi.spyOn(api, 'listEvaluationSets').mockResolvedValue([])
    vi.spyOn(api, 'fetchEvaluationDetail').mockResolvedValue(evaluation({ evaluation_id: 'ev-new', lifecycle: 'running' }))
  })

  afterEach(() => {
    mounted.splice(0).forEach((wrapper) => wrapper.unmount())
    setCurrentUser(null)
    document.body.innerHTML = ''
  })

  it('lists evaluations by task with the score or an honest state', async () => {
    const wrapper = await mountPanel()

    expect(api.fetchEvaluationGroups).toHaveBeenCalledWith({ limit: 20, cursor: null })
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
    const search = vi.spyOn(api, 'fetchEvaluationGroups').mockResolvedValue({ items: [groups[2]], next_cursor: null })

    await wrapper.find('.detail-search input').setValue('docs')
    await new Promise((resolve) => setTimeout(resolve, 350))
    await flushPromises()

    expect(search).toHaveBeenCalledWith({ limit: 20, cursor: null, q: 'docs' })
    const heads = wrapper.findAll('.group-head')
    expect(heads).toHaveLength(1)
    expect(heads[0].text()).toContain('Docs set')
  })

  it('loads the next page with the cursor', async () => {
    const wrapper = await mountPanel()

    const more = wrapper.find('.load-more button')
    expect(more.exists()).toBe(true)
    const nextPage = vi.spyOn(api, 'fetchEvaluationGroups').mockResolvedValue({
      items: [adhocGroup(evaluation({ evaluation_id: 'ev-page-2' }))],
      next_cursor: null,
    })
    await more.trigger('click')
    await flushPromises()

    expect(nextPage).toHaveBeenCalledWith({ limit: 20, cursor: 'cursor-2' })
    expect(wrapper.findAll('.group-head')).toHaveLength(4)
    expect(wrapper.find('.load-more').exists()).toBe(false)
  })

  it('opens the new-evaluation modal and closes it when every target started', async () => {
    const wrapper = await mountPanel()

    await wrapper.find('.detail-actions .ui-btn--primary').trigger('click')
    await flushPromises()
    const modal = wrapper.findComponent(AiEvaluationStartModal)
    expect(modal.props('open')).toBe(true)
    expect(modal.props('mode')).toBe('new')
    expect(api.listEvaluationSets).toHaveBeenCalled()

    modal.vm.$emit('started', { started: [evaluation({ evaluation_id: 'ev-new', lifecycle: 'running' })], failed: [] })
    await flushPromises()

    expect(modal.props('open')).toBe(false)
    expect(api.fetchEvaluationGroups).toHaveBeenCalledTimes(2)
    expect(wrapper.emitted('changed')).toBeTruthy()
  })

  it('hands the AI list to the new-evaluation modal', async () => {
    const wrapper = await mountPanel([providers[0]])

    await wrapper.find('.detail-actions .ui-btn--primary').trigger('click')
    await flushPromises()
    expect(wrapper.findComponent(AiEvaluationStartModal).props('providers')).toEqual([providers[0]])
  })

  it('shows results read-only to a non-administrator', async () => {
    setCurrentUser({ username: 'member', email: null, isAdmin: false })
    vi.spyOn(api, 'fetchEvaluationGroups').mockResolvedValue({
      items: [adhocGroup(evaluation({ evaluation_id: 'ev-running', lifecycle: 'running', total_score: null, final_score: null }))],
      next_cursor: null,
    })
    const wrapper = await mountPanel()

    expect(wrapper.find('.detail-actions').exists()).toBe(false)
    expect(wrapper.find('.group-head .row-actions').exists()).toBe(false)
    expect(await expandAll(wrapper)).toHaveLength(1)
    expect(wrapper.find('.action-btn--danger').exists()).toBe(false)
  })
})

// evaluation dates follow the app's language, not the browser's default (jsdom's here), and an
// open list / detail re-renders on a language switch; the stored timestamp is not changed.
describe('evaluation dates follow the app language (0088 F09)', () => {
  const STAMP = '2026-09-30T00:00:00Z'
  const shown = (locale: string) => new Date(STAMP).toLocaleString(locale)

  beforeEach(() => {
    vi.restoreAllMocks()
    i18n.global.locale.value = 'ja'
    setCurrentUser({ username: 'admin', email: null, isAdmin: true })
    vi.spyOn(api, 'fetchEvaluationGroups').mockResolvedValue({ items: [adhocGroup(evaluation({ created_at: STAMP }))], next_cursor: null })
    vi.spyOn(api, 'listEvaluationSets').mockResolvedValue([])
    vi.spyOn(api, 'fetchEvaluationDetail').mockResolvedValue(evaluation({ started_at: STAMP, finished_at: null }))
  })

  afterEach(() => {
    mounted.splice(0).forEach((wrapper) => wrapper.unmount())
    setCurrentUser(null)
    document.body.innerHTML = ''
    i18n.global.locale.value = 'ko'
  })

  it('the list uses the app language and changes with it', async () => {
    expect(shown('ja')).not.toBe(shown('en'))
    const wrapper = await mountPanel()
    expect(wrapper.find('.date-cell').text()).toBe(shown('ja'))
    i18n.global.locale.value = 'en'
    await flushPromises()
    expect(wrapper.find('.date-cell').text()).toBe(shown('en'))
    expect(api.fetchEvaluationGroups).toHaveBeenCalledTimes(1)
  })

  it('the open detail uses the app language and changes with it', async () => {
    const wrapper = mount(AiEvaluationDetailModal, { props: { open: true, evaluationId: 'ev-1' }, attachTo: document.body, global: { plugins: [i18n] } })
    mounted.push(wrapper)
    await flushPromises()
    const meta = () => document.querySelector('.meta')?.textContent ?? ''
    expect(meta()).toContain(shown('ja'))
    i18n.global.locale.value = 'ko'
    await flushPromises()
    expect(meta()).toContain(shown('ko'))
    expect(meta()).not.toContain(shown('ja'))
  })
})
