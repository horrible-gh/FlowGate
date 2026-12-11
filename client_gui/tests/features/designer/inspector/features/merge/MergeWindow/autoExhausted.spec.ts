import { beforeEach, describe, expect, it } from 'vitest'
import { mergeQ, mergeWindowScreen, mountMergeWindow } from '@testkit/seed/features/designer/inspector/features/merge/mergeScreen'
import { mergeCard, mergeReply, mergeServer } from '@testkit/seed/features/designer/inspector/features/merge/mergeServer'
import { MERGE_VERDICT, mergeAttempt, mergeExhausted } from '@testkit/seed/features/designer/inspector/features/merge/mergeWire'
import { fakeClock } from '@testkit/time/fakeClock'
import { waitUntil } from '@testkit/time/waitUntil'

beforeEach(() => {
  fakeClock()
})

const textsOf = (wrapper: Parameters<typeof mergeQ>[0], test: string) => wrapper.findAll(`[data-test="${test}"]`).map((element) => element.text())

describe('the window after the automatic resolution ran out of tries', () => {
  it('lists the unresolved files and parts and each try with its reason and AI, and keeps the manual buttons', async () => {
    const card = mergeCard()
    const server = mergeServer(card, [mergeReply({ auto_resolve: mergeExhausted() })])
    const wrapper = await mountMergeWindow(card)
    expect(mergeWindowScreen(wrapper)).toBe('needs_choice')
    const box = mergeQ(wrapper, 'merge-auto-box')
    expect(box.attributes('data-auto-state')).toBe('exhausted')
    expect(box.find('h4').text()).toBe('자동 해결 실패 (3회)')
    expect(box.find('[data-test="merge-auto-text"]').exists()).toBe(false)
    expect(box.find('h4').classes()).toContain('is-danger')
    expect(wrapper.findAll('[data-test="merge-auto-file"]').map((row) => row.find('code').text())).toEqual(['src/queue.ts', 'src/other.ts'])
    expect(textsOf(wrapper, 'merge-auto-hunks')).toEqual(['12–18, 40행'])
    expect(textsOf(wrapper, 'merge-auto-no-hunks')).toEqual(['충돌 구간 정보 없음'])
    expect(wrapper.findAll('[data-test="merge-auto-reason-raw"]')).toHaveLength(0)
    const rows = wrapper.findAll('[data-test="merge-auto-attempt"]')
    expect(rows.map((row) => row.find('[data-test="merge-auto-ai"]').text())).toEqual(['Claude', 'Claude', 'Codex'])
    expect(rows.map((row) => row.find('[data-test="merge-auto-result"]').text())).toEqual(['충돌이 남음', '검사 실패', 'AI 오류'])
    expect(rows.map((row) => row.find('[data-test="merge-auto-reason"]').text())).toEqual(['충돌 표시가 남았습니다', 'test_upload_queue 실패', 'AI 실행 오류'])
    expect(rows[1].text()).toContain('2번째')
    expect(rows[1].text()).toContain('다시 얹고 AI로 해결')
    expect(rows[2].text()).toContain('다른 AI로 해결')
    // The automatic box is the window's one box; the buttons sit in its pinned footer.
    for (const test of ['merge-ai', 'merge-pick-open', 'merge-discard']) expect(mergeQ(wrapper, 'merge-foot').find(`[data-test="${test}"]`).exists()).toBe(true)
    expect(mergeQ(wrapper, 'merge-files').exists()).toBe(false)
    expect(server.actions()).toEqual([])
  })

  it('still starts the AI by hand from the AI button', async () => {
    const card = mergeCard()
    const server = mergeServer(
      card,
      [mergeReply({ auto_resolve: mergeExhausted() })],
      [mergeReply({ state: 'catching_up', resolving: { run_id: 'r2' }, actions: [], auto_resolve: null })],
    )
    const wrapper = await mountMergeWindow(card)
    await mergeQ(wrapper, 'merge-ai').trigger('click')
    await waitUntil(() => server.actions().length === 1)
    expect(server.actions()).toEqual([{ action: 'ai_resolve', expected_attempt_id: 'att_4' }])
    await waitUntil(() => !mergeQ(wrapper, 'merge-auto-box').exists())
    expect(mergeQ(wrapper, 'merge-auto-box').exists()).toBe(false)
  })

  it('reads in English too', async () => {
    const card = mergeCard()
    mergeServer(card, [mergeReply({ auto_resolve: mergeExhausted() })])
    const wrapper = await mountMergeWindow(card, undefined, { locale: 'en' })
    expect(mergeQ(wrapper, 'merge-auto-box').find('h4').text()).toBe('Automatic resolution failed (3 tries)')
    expect(wrapper.find('[data-test="merge-auto-hunks"]').text()).toBe('lines 12–18, 40')
  })

  it('leaves the picking screen without the automatic box', async () => {
    const card = mergeCard()
    mergeServer(card, [mergeReply({ auto_resolve: mergeExhausted() })])
    const wrapper = await mountMergeWindow(card)
    await mergeQ(wrapper, 'merge-pick-open').trigger('click')
    expect(mergeWindowScreen(wrapper)).toBe('pick')
    expect(mergeQ(wrapper, 'merge-auto-box').exists()).toBe(false)
  })

  it.each([
    ['ko', 'AI 오류', '실패', '충돌 구간 정보 없음'],
    ['en', 'AI error', 'Failed', 'No conflict part information'],
    ['ja', 'AI エラー', '失敗', '競合箇所の情報なし'],
  ] as const)('%s: words an AI error and an unknown result, never the raw code', async (locale, aiError, unknown, noHunks) => {
    const card = mergeCard()
    const base = mergeExhausted()
    const attempts = [
      ...base.attempts.slice(0, 2),
      mergeAttempt(3, { result: 'provider_failed', reason: 'x', ended_at: 'x' }),
      mergeAttempt(4, { result: 'ai_error', reason: 'exit 1', ended_at: 'x' }),
    ]
    mergeServer(card, [mergeReply({ auto_resolve: { ...base, attempts } })])
    const wrapper = await mountMergeWindow(card, undefined, { locale })
    expect(textsOf(wrapper, 'merge-auto-result').slice(2)).toEqual([unknown, aiError])
    expect(wrapper.text()).not.toContain('provider_failed')
    expect(wrapper.find('[data-test="merge-auto-no-hunks"]').text()).toBe(noHunks)
  })

  it('shows a check failure as one readable line with the raw JSON only inside the fold', async () => {
    const card = mergeCard()
    const attempts = [
      mergeAttempt(1, { result: 'check_failed', reason: MERGE_VERDICT, ended_at: 'x' }),
      mergeAttempt(2, { result: 'check_failed', reason: MERGE_VERDICT, reason_summary: '구문 검사 실패: queue.py 42행', ended_at: 'x' }),
    ]
    mergeServer(card, [mergeReply({ auto_resolve: { ...mergeExhausted(), attempts } })])
    const wrapper = await mountMergeWindow(card)
    const reasons = textsOf(wrapper, 'merge-auto-reason')
    expect(reasons).toEqual(['python_ast · server/app/queue.py:42 · invalid syntax (+1)', '구문 검사 실패: queue.py 42행'])
    for (const reason of reasons) expect(reason).not.toContain('{')
    const folds = wrapper.findAll('[data-test="merge-auto-reason-raw"]')
    expect(folds).toHaveLength(2)
    expect(folds[0].element.tagName).toBe('DETAILS')
    expect(folds[0].find('summary').text()).toBe('원문 보기')
    expect(folds[0].find('pre').text()).toBe(MERGE_VERDICT)
  })

  it('says per file that there is no conflict part information instead of leaving a blank', async () => {
    const card = mergeCard()
    mergeServer(card, [mergeReply({ auto_resolve: mergeExhausted({ unresolved: [{ path: 'a.ts', hunks: [] }, { path: 'b.ts' }] }) })])
    const wrapper = await mountMergeWindow(card)
    expect(wrapper.findAll('[data-test="merge-auto-file"]')).toHaveLength(2)
    expect(wrapper.findAll('[data-test="merge-auto-hunks"]')).toHaveLength(0)
    expect(textsOf(wrapper, 'merge-auto-no-hunks')).toEqual(['충돌 구간 정보 없음', '충돌 구간 정보 없음'])
  })
})
