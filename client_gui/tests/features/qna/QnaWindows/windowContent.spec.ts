import { beforeEach, describe, expect, it } from 'vitest'
import { qnaAnswer, qnaAskedAt, qnaDoc, qnaQuestion, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import { qnaMountWindows, qnaModeBadge, qnaOptionsOf, qnaWindowHas, qnaWindowIds, qnaWindowOf, qnaWindowText } from '@testkit/seed/features/qna/qnaWindowScreen'

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
})

describe('the question window', () => {
  it('shows the full question, its answers and the full form, with no edit badge', async () => {
    await qnaMountWindows(qnaTarget(), [10, 11])
    expect(qnaWindowText(10, 'qna-window-body')).toBe('어느 범위를 조사할까요?')
    expect(qnaWindowText(10, 'qna-window-asker')).toBe('질문: AI · Claude Opus 5.5')
    // The context above the form: the full document id and when it was asked.
    expect(qnaWindowText(10, 'qna-window-doc')).toBe(`문서: ${qnaDoc}`)
    expect(qnaWindowText(10, 'qna-window-asked-at')).toBe(`질문 시각: ${new Date(qnaAskedAt).toLocaleString('ko')}`)
    expect(qnaWindowHas(10, 'qna-window-blocked')).toBe(false)
    expect(qnaWindowHas(10, 'qna-window-options')).toBe(false)
    expect(qnaWindowHas(10, 'qna-window-form')).toBe(true)
    expect(qnaOptionsOf(10)).toHaveLength(2)
    expect(qnaModeBadge()).toBeNull()
    expect(qnaWindowText(10, 'qna-window-state')).toBe('미답변')
    expect(qnaWindowText(11, 'qna-window-body')).toBe('범위를 가정했습니다.')
    // No registration time sent: none shown (the API has no time the question changed).
    expect(qnaWindowHas(11, 'qna-window-asked-at')).toBe(false)
    expect(qnaWindowOf(11)!.querySelectorAll('[data-test="qna-window-answer"]')).toHaveLength(1)
    expect(qnaWindowHas(11, 'qna-window-form')).toBe(false)
    // An answered question of a writable Flow is not read only either.
    expect(qnaModeBadge()).toBeNull()
    expect(qnaWindowIds()).toEqual(['10', '11'])
  })

  it('keeps the long title as the shrinking part with its full text as a tooltip, and the badge apart', async () => {
    const long = '아주 긴 질문 제목 '.repeat(12).trim()
    server.item(qnaDoc, 10).title = long
    await qnaMountWindows(qnaTarget({ readOnly: 'conflict' }), [10])
    const panel = qnaWindowOf(10)!.closest('.ui-modeless-panel')!
    const sub = panel.querySelector<HTMLElement>('[data-test="qna-window-sub"]')!
    expect(sub.textContent).toBe(`Q1 · ${long}`)
    expect(sub.getAttribute('title')).toBe(`Q1 · ${long}`)
    const mode = panel.querySelector<HTMLElement>('[data-test="qna-window-mode"]')!
    // The badge is a sibling after the title, not inside the text that is cut with an ellipsis.
    expect(sub.contains(mode)).toBe(false)
    expect(mode.parentElement).toBe(sub.parentElement)
    expect(mode.textContent).toBe('읽기 전용')
    expect(mode.getAttribute('title')).toBe('플로우 소유가 충돌해 읽기 전용입니다.')
    // A Flow whose answers stay closed shows no answer form in the window.
    expect(qnaWindowHas(10, 'qna-window-form')).toBe(false)
  })

  it('reads each answer as a person by name, an AI with its provider, an AI whose run is not linked, with its time and run number', async () => {
    server.thread().push(
      qnaQuestion({
        id: 14,
        seq: 5,
        title: '답변 출처',
        body: '누가 답했나요?',
        answers: [
          qnaAnswer({ id: 61, body: '제가 답했습니다.', author_name: 'Kim', created_at: qnaAskedAt }),
          qnaAnswer({ id: 62, body: 'AI 답', author_kind: 'ai', author_provider: { ai_run_id: 'run-7', ai_provider_name: 'Codex' } }),
          qnaAnswer({ id: 63, body: '연결 안 됨', author_kind: 'ai', author_provider: { ai_run_id: 'run-8' } }),
        ],
      }),
    )
    await qnaMountWindows(qnaTarget(), [14])
    const texts = (test: string) => [...qnaWindowOf(14)!.querySelectorAll(`[data-test="${test}"]`)].map((el) => el.textContent)
    expect(texts('qna-window-answer-side')).toEqual(['답: Kim', '답: AI · Codex', '답: AI(실행 기록 연결 안 됨)'])
    expect(texts('qna-window-answer-at')).toEqual([`답변 시각: ${new Date(qnaAskedAt).toLocaleString('ko')}`])
    expect(texts('qna-window-answer-run')).toEqual(['실행 번호: run-7', '실행 번호: run-8'])
    expect([...qnaWindowOf(14)!.querySelectorAll('[data-test="qna-window-answer"]')].map((el) => el.getAttribute('data-side-class'))).toEqual(['human', 'ai_named', 'ai_run_only'])
  })
})
