// A run or a result record made through a chat, and an overall comment saved from one, name the chat and the
// person who called it — in the run history row and in the report window (the server's `chat_caller` / `via`).
import { describe, expect, it } from 'vitest'
import { toTestSpecRun, toTestSpecScenario, toTestSpecView } from '@/features/document'
import testSpecMessages from '@/features/designer/inspector/features/testSpec/messages'
import { testSpecHistory } from '@/features/designer/inspector/features/testSpec/testSpecModel'
import { reportCommentBy } from '@/features/designer/inspector/features/testSpec/windows/reportWindowModel'
import { runRow, tsDocument } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'

const CALLER = { id: 'u-7', name: '홍길동' }

describe('a run made through a chat', () => {
  it('carries the person who called the chat; any other run carries none', () => {
    expect(toTestSpecRun(runRow('c', { triggered_via: 'chat', chat_caller: CALLER }))?.chatCaller).toEqual(CALLER)
    expect(toTestSpecRun(runRow('i', { triggered_via: 'chat', chat_caller: { id: 'u-7', name: null } }))?.chatCaller).toEqual({ id: 'u-7', name: 'u-7' })
    expect(toTestSpecRun(runRow('u'))?.chatCaller).toBeNull()
  })

  it('the history row names the chat caller, and only on the chat run', () => {
    const view = toTestSpecView(tsDocument({ run_history: [runRow('c', { triggered_via: 'chat', chat_caller: CALLER }), runRow('u')] }))
    const rows = testSpecHistory(view)

    expect(rows.map((row) => [row.runId, row.chatBy])).toEqual([['c', '홍길동'], ['u', null]])
  })

  it('uses the localized chat caller label in Korean, English and Japanese for the history row and the report window', () => {
    expect(testSpecMessages.ko.card.chat_by).toBe('채팅에서 ({name})')
    expect(testSpecMessages.en.card.chat_by).toContain('{name}')
    expect(testSpecMessages.ja.card.chat_by).toContain('{name}')
    expect(testSpecMessages.ko.window.report.chat_by).toBe('채팅에서 ({name})')
    expect(testSpecMessages.en.window.report.chat_by).toContain('{name}')
    expect(testSpecMessages.ja.window.report.chat_by).toContain('{name}')
  })
})

describe('an overall comment saved from a chat', () => {
  it('keeps the chat path and the caller as its writer', () => {
    const scenario = toTestSpecScenario({ run_id: 'r', counts: {}, cases: [], overall_comment: 'ok',
      overall_comment_by: { kind: 'ai', via: 'chat', id: 'u-7', name: '홍길동', at: '2026-12-14T01:00:00Z' } })

    expect(scenario?.overallCommentBy).toEqual({ kind: 'ai', via: 'chat', name: '홍길동', at: '2026-12-14T01:00:00Z' })
    expect(reportCommentBy(scenario?.overallCommentBy)).toEqual({ who: '홍길동', at: '2026-12-14T01:00:00Z', chat: true })
  })

  it('a card AI comment stays "AI" and a person stays their name, without the chat path', () => {
    expect(reportCommentBy({ kind: 'ai', name: '', at: null })).toEqual({ who: 'AI', at: null, chat: false })
    expect(reportCommentBy({ kind: 'human', name: '김', at: null })).toEqual({ who: '김', at: null, chat: false })
  })
})
