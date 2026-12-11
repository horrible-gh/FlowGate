import { describe, expect, it } from 'vitest'
import {
  buildQuickBody,
  escapeQuickTitle,
  parseQuickBody,
  quickBlock,
  type QuickMarkupItem,
} from '@/features/conversation/quickMessages/quickMarkup'

// a message sent with quick messages shows only the typed text, and
// under it the small titles in their kind colour; the AI still gets the quick message text (the markers are part of
// the body). Old messages and broken markers are shown as written.
const STICKY: QuickMarkupItem = { kind: 'sticky', title: 'Dev2확인', message: '서버 정보를 확인해 주세요.\n둘째 줄' }
const ONCE: QuickMarkupItem = { kind: 'once', title: '반려정리', message: '반려 사유를 정리해 주세요.' }

/** What the server stores: NFC, CRLF -> LF, line ends and the whole body trimmed (normalize_body). */
const stored = (body: string) => body.normalize('NFC').replace(/\r\n?/g, '\n').split('\n').map((l) => l.trimEnd()).join('\n').trim()

describe('quick message markers (build / parse)', () => {
  it('round-trips the typed text and several quick messages in order', () => {
    const body = buildQuickBody('요약해 줘', [STICKY, ONCE])
    expect(body).toBe(
      '요약해 줘\n\n<!--fg-quick kind="sticky" title="Dev2확인"-->\n서버 정보를 확인해 주세요.\n둘째 줄\n<!--/fg-quick-->' +
      '\n\n<!--fg-quick kind="once" title="반려정리"-->\n반려 사유를 정리해 주세요.\n<!--/fg-quick-->',
    )
    expect(parseQuickBody(body)).toEqual({ text: '요약해 줘', quick: [STICKY, ONCE] })
    expect(parseQuickBody(stored(body))).toEqual({ text: '요약해 줘', quick: [STICKY, ONCE] })
    expect(parseQuickBody(body.replace(/\n/g, '\r\n'))).toEqual({ text: '요약해 줘', quick: [STICKY, ONCE] })
  })

  it('keeps the quick message text unchanged in the body (what the AI reads)', () => {
    const body = buildQuickBody('질문', [STICKY])
    expect(body).toContain(`\n${STICKY.message}\n`)
  })

  it('a send with quick messages only starts with the first block and parses to an empty text', () => {
    const body = buildQuickBody('   ', [ONCE])
    expect(body).toBe(quickBlock(ONCE))
    expect(parseQuickBody(body)).toEqual({ text: '', quick: [ONCE] })
  })

  it('escapes quotes, --> , & and line breaks in a title so it can never close the marker', () => {
    const odd: QuickMarkupItem = { kind: 'once', title: 'a"b-->c&<d>\ne', message: '문구' }
    expect(escapeQuickTitle(odd.title)).toBe('a&quot;b--&gt;c&amp;&lt;d&gt;&#10;e')
    const body = buildQuickBody('x', [odd])
    expect(body.split('-->').length).toBe(3) // only the open and the close marker end in -->
    expect(parseQuickBody(body)).toEqual({ text: 'x', quick: [odd] })
    expect(parseQuickBody(buildQuickBody('', [{ ...odd, title: '&amp;' }]))?.quick[0].title).toBe('&amp;')
  })

  it('a body without markers (old messages, card 2 messages) is not parsed', () => {
    expect(parseQuickBody('그냥 메시지')).toBeNull()
    expect(parseQuickBody('요약해 줘\n근거를 붙여 주세요.')).toBeNull()
    expect(parseQuickBody('')).toBeNull()
    expect(parseQuickBody(null)).toBeNull()
  })

  it('a broken or unpaired marker is not parsed (the body is shown as written)', () => {
    const good = buildQuickBody('요약', [STICKY, ONCE])
    expect(parseQuickBody(good.replace('<!--/fg-quick-->\n\n<!--fg-quick kind="once"', '\n<!--fg-quick kind="once"'))).toBeNull()
    expect(parseQuickBody(good.slice(0, good.lastIndexOf('<!--/fg-quick-->')))).toBeNull()
    expect(parseQuickBody(`${good}\n뒤에 쓴 글`)).toBeNull()
    expect(parseQuickBody(good.replace('kind="once"', 'kind="weird"'))).toBeNull()
    expect(parseQuickBody(good.replace('title="반려정리"', 'title="반려"정리"'))).toBeNull()
    expect(parseQuickBody(`<!--/fg-quick-->\n${quickBlock(ONCE)}`)).toBeNull()
    expect(parseQuickBody(`앞 <!--fg-quick kind="once" title="t"-->\n문구\n<!--/fg-quick-->`)).toBeNull()
    expect(parseQuickBody(quickBlock({ kind: 'once', title: 't', message: 'a\n<!--/fg-quick-->\nb' }))).toBeNull()
    expect(parseQuickBody('<!--fg-quick kind="once" title="t"-->\n\n<!--/fg-quick-->')).toBeNull()
  })
})
