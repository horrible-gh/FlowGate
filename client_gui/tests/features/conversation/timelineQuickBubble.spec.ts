import { describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import TimelineMessage from '@/features/conversation/TimelineMessage.vue'
import { buildQuickBody, type QuickMarkupItem } from '@/features/conversation/quickMessages/quickMarkup'
import type { ConversationTurn } from '@/features/conversation/types'

// flowgate.v02test.0072 card 4: the sent bubble of a message with quick messages shows the typed text and its titles.
const STICKY: QuickMarkupItem = { kind: 'sticky', title: 'Dev2확인', message: '서버 정보를 확인해 주세요.\
둘째 줄' }
const ONCE: QuickMarkupItem = { kind: 'once', title: '반려정리', message: '반려 사유를 정리해 주세요.' }

/** What the server stores: NFC, CRLF -> LF, line ends and the whole body trimmed (normalize_body). */
const stored = (body: string) => body.normalize('NFC').replace(/\r\
?/g, '\
').split('\
').map((l) => l.trimEnd()).join('\
').trim()

const userTurn = (body: string): ConversationTurn => ({ seq: 7, speaker: 'user', body, createdAt: '2026-11-22T09:00:00Z', displayName: null })

async function mountMessage(turn: ConversationTurn, props: Record<string, unknown> = {}): Promise<VueWrapper> {
  const { wrapper } = await mountApp(TimelineMessage, {
    props: { turn, pending: false, failed: false, ...props },
  })
  return wrapper
}

describe('the sent bubble', () => {
  it('shows only the typed text, then the titles in row order in their kind colour, with the text on hover', async () => {
    const w = await mountMessage(userTurn(stored(buildQuickBody('뮤ㅇ', [STICKY, ONCE]))))
    expect(w.get('[data-test="tl-user-text"]').text()).toBe('뮤ㅇ')
    expect(w.text()).not.toContain('서버 정보를 확인해 주세요.')
    expect(w.text()).not.toContain('fg-quick')
    const titles = w.findAll('[data-test="tl-quick-title"]')
    expect(titles.map((t) => t.text())).toEqual(['Dev2확인', '반려정리'])
    expect(titles.map((t) => t.attributes('data-kind'))).toEqual(['sticky', 'once'])
    expect(titles[0].classes()).toContain('is-sticky')
    expect(titles[1].classes()).toContain('is-once')
    expect(titles[0].attributes('title')).toBe(STICKY.message)
    expect(titles[1].attributes('title')).toBe(ONCE.message)
  })

  it('a send with quick messages only shows the titles only', async () => {
    const w = await mountMessage(userTurn(buildQuickBody('', [ONCE])))
    expect(w.find('[data-test="tl-user-text"]').exists()).toBe(false)
    expect(w.findAll('[data-test="tl-quick-title"]').map((t) => t.text())).toEqual(['반려정리'])
  })

  it('the pending bubble is shown the same way', async () => {
    const w = await mountMessage(userTurn(buildQuickBody('질문', [ONCE])), { pending: true })
    expect(w.get('[data-test="tl-user-text"]').text()).toBe('질문')
    expect(w.findAll('[data-test="tl-quick-title"]')).toHaveLength(1)
  })

  it('an old message and a broken marker are shown as written', async () => {
    const old = await mountMessage(userTurn('요약해 줘\
근거를 붙여 주세요.'))
    expect(old.find('[data-test="tl-quick-msg"]').exists()).toBe(false)
    expect(old.get('.tl-text').text()).toBe('요약해 줘\
근거를 붙여 주세요.')
    const brokenBody = buildQuickBody('질문', [ONCE]).replace('<!--/fg-quick-->', '')
    const broken = await mountMessage(userTurn(brokenBody))
    expect(broken.find('[data-test="tl-quick-msg"]').exists()).toBe(false)
    expect(broken.get('.tl-text').text()).toBe(brokenBody.trim())
  })

  it('copy button uses the body as written, markers included', async () => {
    const clipboard = clipboardFake()
    const body = buildQuickBody('질문', [STICKY])
    const w = await mountMessage(userTurn(body))
    await w.get('[data-test="tl-copy"]').trigger('click')
    await settle(2)
    expect(clipboard.writes).toEqual([body])
  })

  it('an AI message is not touched (Markdown as before)', async () => {
    const w = await mountMessage({ ...userTurn(buildQuickBody('x', [ONCE])), speaker: 'ai', displayName: 'Claude' })
    expect(w.find('[data-test="tl-quick-msg"]').exists()).toBe(false)
    expect(w.find('[data-test="tl-md"]').exists()).toBe(true)
  })
})
