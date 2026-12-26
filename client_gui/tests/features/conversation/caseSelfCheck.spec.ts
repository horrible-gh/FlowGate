// A chat AI asks to judge the test cases it fixed: the request block, its decision, and the switch that approves it at once.
import { beforeEach, describe, expect, it } from 'vitest'
import { DEFAULT_CHAT_SETTINGS, decideCaseSelfCheck, fetchActivities, toChatSettings } from '@/features/conversation/api'
import { chatEventRefresh } from '@/features/conversation/conversationEvents'
import type { ConversationActivity } from '@/features/conversation/types'
import { resetAiFavoritesCache } from '@shared/aiFavorites'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden, networkError } from '@testkit/network/httpErrors'
import { conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { mountPanel, type MountedPanel } from '@testkit/seed/features/conversation/panelMount'
import { resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'
import { mountSettings, serveAiPrefs } from '@testkit/seed/features/conversation/settingsWindowFixture'
import { settle } from '@testkit/time/settle'

const CHAT = 'p.m.0001.0002-CH'
const DECIDE = 'POST /api/v1/case-self-checks/:id/decision'
const ACTIVITY = 'GET /api/v1/chat-activity/:id'

type Verdict = 'pass' | 'fail' | null
const cases = (...verdicts: Verdict[]) => verdicts.map((verdict, i) => ({ case_id: `c${i}`, case_label: `TC-10${i + 5}`, exec_id: `x${i}`, verdict }))
const request = (extra: Record<string, unknown> = {}) => ({
  request_id: 'q1', ai_run_id: 'run-1', scenario_id: 's1', provider_name: 'Claude Opus 5.6', status: 'pending', auto_approved: false,
  error_code: null, created_at: '2026-10-06T09:00:00Z', cases: cases(null, null), anchor_seq: 2, anchor_position: 'after', anchor_state: 'reply', ...extra,
})

/** What the server answers from now on. */
const serve = (...requests: unknown[]) => apiFake.on(ACTIVITY, apiFake.ok({ case_self_checks: requests }))

async function open(...requests: unknown[]): Promise<MountedPanel> {
  serve(...requests)
  const panel = await mountPanel(
    {
      chats: [{ id: CHAT, title: 'Fix', updatedAt: '2026-10-06T09:00:00Z' }],
      turns: { [CHAT]: [conversationTurn(1, 'user', 'judge it yourself'), conversationTurn(2, 'ai', 'asked')] },
    },
    {},
    { listActivities: (chatId: string): Promise<ConversationActivity[]> => fetchActivities(chatId), decideCaseSelfCheck },
  )
  await settle(2)
  return panel
}

const texts = (panel: MountedPanel, id: string) => panel.findAll(id).map((node) => node.text())

async function press(panel: MountedPanel, id: string): Promise<void> {
  await panel.find(id).trigger('click')
  await settle(3)
}

describe('the self-check request of a chat AI', () => {
  it('names the model and the cases, with the two decisions', async () => {
    const panel = await open(request())
    expect(texts(panel, 'tl-self-check-title')).toEqual(['테스트 케이스 셀프체크 요청 · Claude Opus 5.6'])
    expect(texts(panel, 'tl-self-check-text')).toEqual(['고친 AI가 직접 검수합니다.'])
    expect(texts(panel, 'tl-self-check-case')).toEqual(['TC-105', 'TC-106'])
    expect(texts(panel, 'tl-self-check-approve')).toEqual(['승인'])
    expect(texts(panel, 'tl-self-check-reject')).toEqual(['거절'])
  })

  it('sends the approval, then shows the verdict of each case', async () => {
    const decided = apiFake.on(DECIDE, apiFake.ok({ ok: true, request: {} }))
    const panel = await open(request())
    serve(request({ status: 'approved', cases: cases('pass', 'fail') }))
    await press(panel, 'tl-self-check-approve')
    expect(decided.requests.map((sent) => [sent.path, sent.body])).toEqual([['/api/v1/case-self-checks/q1/decision', { decision: 'approve' }]])
    expect(texts(panel, 'tl-self-check-title')).toEqual(['테스트 케이스 셀프체크 · Claude Opus 5.6'])
    expect(texts(panel, 'tl-self-check-case')).toEqual(['TC-105 합격', 'TC-106 불합격'])
    expect(panel.find('tl-self-check-outcome').exists()).toBe(false)
    expect(panel.find('tl-self-check-approve').exists()).toBe(false)
  })

  it('sends the rejection and closes the request', async () => {
    const decided = apiFake.on(DECIDE, apiFake.ok({ ok: true, request: {} }))
    const panel = await open(request())
    serve(request({ status: 'rejected' }))
    await press(panel, 'tl-self-check-reject')
    expect(decided.requests.map((sent) => sent.body)).toEqual([{ decision: 'reject' }])
    expect(texts(panel, 'tl-self-check-outcome')).toEqual(['거절됨'])
    expect(panel.find('tl-self-check-reject').exists()).toBe(false)
  })

  it('says that the setting approved it', async () => {
    const panel = await open(request({ status: 'approved', auto_approved: true, cases: cases('pass', null) }))
    expect(texts(panel, 'tl-self-check-outcome')).toEqual(['자동 승인됨'])
    expect(texts(panel, 'tl-self-check-case')).toEqual(['TC-105 합격', 'TC-106'])
    expect(panel.find('tl-self-check-approve').exists()).toBe(false)
  })

  it('takes the buttons from a person who may not decide, and keeps them after a lost connection', async () => {
    apiFake.on(DECIDE, networkError(), forbidden())
    const panel = await open(request())
    await press(panel, 'tl-self-check-approve')
    expect(texts(panel, 'tl-self-check-failure')).toEqual(['서버에 연결하지 못했습니다'])
    await press(panel, 'tl-self-check-approve')
    expect(texts(panel, 'tl-self-check-failure')).toEqual(['권한이 없습니다'])
    expect(panel.find('tl-self-check-approve').exists()).toBe(false)
  })

  it('is read again when the server says it changed', () => {
    const frame = { type: 'case_self_check_updated', payload: { doc_id: CHAT }, groupId: 'p.m.0001', docId: null }
    expect(chatEventRefresh(frame, { projectId: 'p', groupId: 'p.m.0001', chatId: CHAT })).toEqual({ activities: true })
  })
})

describe('the switch that approves self-checks at once', () => {
  beforeEach(() => {
    resetCapabilities()
    serveAiPrefs()
    resetAiFavoritesCache()
  })

  it('is off by default, sits under the title AI and saves only itself', async () => {
    expect(toChatSettings({}).caseSelfCheckAutoApprove).toBe(false)
    expect(toChatSettings({ settings: { case_self_check_auto_approve: true } }).caseSelfCheckAutoApprove).toBe(true)
    const w = await mountSettings({ settings: { ...DEFAULT_CHAT_SETTINGS } })
    await w.get('[data-test="conv-settings-btn"]').trigger('click')
    await w.findAll('[role="tab"]')[2]!.trigger('click')
    await settle()
    const toggle = w.get('[data-test="conv-setting-self-check-auto"]')
    expect(toggle.attributes()).toMatchObject({ role: 'switch', 'aria-checked': 'false', 'aria-label': '테스트 검수모드 자동승인' })
    const titleAi = w.get('[data-test="conv-setting-title-ai"]').element
    expect(titleAi.compareDocumentPosition(toggle.element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    await toggle.trigger('click')
    expect(w.emitted('save')?.map(([patch]) => patch)).toEqual([{ case_self_check_auto_approve: true }])
    expect(toggle.attributes('aria-checked')).toBe('true')
  })
})
