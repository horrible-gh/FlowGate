import { describe, expect, it } from 'vitest'
import { fetchRun } from '@/features/conversation/api'
import { dyingMessagePreview, hiddenDyingLines } from '@/features/conversation/dyingMessage'
import { apiFake } from '@testkit/network/apiFake'

// The last message of a run that ended without a reply turn: its preview text, the count of lines the 3-line clip
// hides, and the run read that carries it.
const W = '작업 폴더/…'

const text = (message: string) => dyingMessagePreview(message, W)?.text

describe('preview text', () => {
  it('is null for an empty message and for one of marks only (the badge stays alone)', () => {
    expect(dyingMessagePreview(null, W)).toBeNull()
    expect(dyingMessagePreview('  \n\n ', W)).toBeNull()
    expect(dyingMessagePreview('```\n```', W)).toBeNull()
    expect(dyingMessagePreview('---\n***', W)).toBeNull()
  })
  it('drops markdown marks and keeps every content line in order', () => {
    expect(dyingMessagePreview('# 제목\n\n- **첫** 항목 `code`\n- [링크](http://x.y/z)\n```\n넷\n```\n다섯', W)).toEqual({
      lines: ['제목', '첫 항목 code', '링크', '넷', '다섯'], text: '제목 첫 항목 code 링크 넷 다섯', lastLineCut: false, totalLines: 5,
    })
  })
  it('drops emphasis marks, never the underscores of a name or a product', () => {
    expect(text('_italic_ *emphasis* __bold__ ~~gone~~')).toBe('italic emphasis bold gone')
    expect(text('snake_case_name 2*3*4')).toBe('snake_case_name 2*3*4')
    expect(text('```js\nconst x = 1\n```')).toBe('const x = 1')
  })
  it('masks token-like values and local absolute paths to their end, never a URL or an API route', () => {
    expect(text('Authorization: Bearer abc.def-123 token=s3cr3t')).toBe('Authorization: Bearer •••• token=••••')
    expect(text('/run/user/1000/flowgate/session 끝')).toBe(`${W} 끝`)
    expect(text('C:\\Program Files\\Flowgate\\session.json 끝')).toBe(`${W} 끝`)
    expect(text('Saved C:/Program Files/Flowgate/session.json')).toBe(`Saved ${W}`)
    expect(text('Saved /config.json and /.env')).toBe(`Saved ${W} and ${W}`)
    expect(text('C:/Users/me/a.txt and/or b')).toBe(`${W} and/or b`)
    expect(text('"C:\\Program Files\\My App\\a b.txt" 끝')).toBe(`"${W}" 끝`)
    expect(text('\\\\server\\share\\x.txt file:///home/u/x ~/proj/a.ts and/or b')).toBe(`${W} ${W} ${W} and/or b`)
    expect(text('/home/u/server/api/x.py /tmp')).toBe(`${W} ${W}`)
    expect(text('GET /flowgate/api/v1/inbox /api/v1/document/x ko/ja/en /help')).toBe('GET /flowgate/api/v1/inbox /api/v1/document/x ko/ja/en /help')
  })
  it('masks before the character cap, so a cut never leaves part of a token or a path', () => {
    const token = 'a1'.repeat(30)
    const p = dyingMessagePreview(`${'x'.repeat(570)} ${token} tail`, W)!
    expect(p.text).not.toContain('a1a1')
    expect(p.text.endsWith('•••• tail')).toBe(true)
    const q = dyingMessagePreview(`${'y'.repeat(590)} C:\\Program Files\\Flowgate\\session.json`, W)!
    expect(q.text).not.toMatch(/Files|Flowgate|session/)
    const r = dyingMessagePreview(`${'z'.repeat(570)} C:/Program Files/Flowgate/session.json`, W)!
    expect(r.text).not.toMatch(/Files|Flowgate|session/)
  })
})

describe('hidden line count (measured against the 3-line clip)', () => {
  const box = (row: number, right = 10) => ({ top: row * 16, bottom: row * 16 + 16, right, width: 10, height: 16 })
  /** 3 rows of 16px, 100px wide; the clamp's "…" is 8px wide. */
  const clip = { bottom: 48, right: 100, ellipsis: 8 }
  it('counts nothing when four short lines share one screen line', () => {
    expect(hiddenDyingLines(dyingMessagePreview('a\nb\nc\nd', W)!, [[box(0)], [box(0)], [box(0)], [box(0)]], clip)).toBe(0)
  })
  it('counts a single line folded past the clip', () => {
    expect(hiddenDyingLines(dyingMessagePreview('one long line', W)!, [[box(0), box(1), box(2), box(3)]], clip)).toBe(1)
  })
  it('counts the lines after the last one shown whole, and has no answer without a layout', () => {
    const p = dyingMessagePreview('a\nb\nc\nd\ne', W)!
    expect(hiddenDyingLines(p, [[box(0)], [box(1)], [box(2)], [box(3)], [box(4)]], clip)).toBe(2)
    expect(hiddenDyingLines(p, [[], [], [], [], []], { bottom: 0, right: 0, ellipsis: 0 })).toBeNull()
  })
})

describe('hidden line count under the clamp "…" at the end of the third row', () => {
  const box = (row: number, right: number) => ({ top: row * 16, bottom: row * 16 + 16, right, width: 10, height: 16 })
  const clip = { bottom: 48, right: 100, ellipsis: 8 }
  const p = () => dyingMessagePreview('a\nb\nc\nd\ne', W)!
  it('counts the line whose end the "…" covers', () => {
    expect(hiddenDyingLines(p(), [[box(0, 90)], [box(1, 90)], [box(2, 99)], [box(3, 20)], [box(4, 20)]], clip)).toBe(3)
    // c ends inside the "…" place while d starts on the same row and runs on past the clip
    expect(hiddenDyingLines(p(), [[box(0, 90)], [box(1, 90)], [box(2, 95)], [box(2, 100), box(3, 50)], [box(4, 20)]], clip)).toBe(3)
  })
  it('keeps a line that ends before the "…", and draws no "…" without overflow', () => {
    expect(hiddenDyingLines(p(), [[box(0, 90)], [box(1, 90)], [box(2, 60)], [box(3, 20)], [box(4, 20)]], clip)).toBe(2)
    expect(hiddenDyingLines(dyingMessagePreview('a\nb\nc', W)!, [[box(0, 90)], [box(1, 90)], [box(2, 100)]], clip)).toBe(0)
  })
})

describe('fetchRun', () => {
  const finished = { run_id: 'r1', status: 'finished', end_reason: 'exited', outcome: 'none', exit_code: 0 }
  const answer = (extra: Record<string, unknown>) => apiFake.on('GET /api/v1/ai-invoke/r1', apiFake.ok({ ...finished, ...extra }))
  it('carries a remote CLI run last message as sent', async () => {
    answer({ last_message: '/home/u/x\nsecond', api_turns_used: null, remote_cli: true })
    expect((await fetchRun('r1')).lastMessage).toBe('/home/u/x\nsecond')
  })
  it('never carries the last message of a server-local CLI run, an API run (already a chat turn) or a blank one', async () => {
    answer({ last_message: 'local words', api_turns_used: null, remote_cli: false })
    expect((await fetchRun('r1')).lastMessage).toBeUndefined()
    answer({ last_message: 'no marker', api_turns_used: null })
    expect((await fetchRun('r1')).lastMessage).toBeUndefined()
    answer({ last_message: 'answer', api_turns_used: 2, remote_cli: false })
    expect((await fetchRun('r1')).lastMessage).toBeUndefined()
    answer({ last_message: '  ', remote_cli: true })
    expect((await fetchRun('r1')).lastMessage).toBeUndefined()
  })
})
