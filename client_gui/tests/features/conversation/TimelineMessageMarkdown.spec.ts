import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import TimelineMessage from '@/features/conversation/TimelineMessage.vue'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import type { ConversationTurn } from '@/features/conversation/types'

// Markdown tables, a copy per code block and the whole-message copy in the Designer chat.
// How long a copy button shows its result before it goes back to the copy icon.
const COPY_FLASH_MS = 1500

const turn = (seq: number, speaker: 'user' | 'ai', body: string): ConversationTurn => ({
  seq, speaker, body, createdAt: '2026-11-09T09:00:00Z', displayName: speaker === 'ai' ? 'Claude Opus 5.5' : null,
})

const TABLE = ['| 이름 | 값 |', '| --- | --- |', '| a | 1 |', '| b | 2 |'].join('\n')
const TWO_CODES = ['첫째:', '', '```ts', 'const a = 1 < 2', '```', '', '둘째:', '', '```sh', 'echo "second"', '```'].join('\n')

async function mountMessage(t: ConversationTurn, props: Record<string, unknown> = {}) {
  return (await mountApp(TimelineMessage, { props: { turn: t, pending: false, failed: false, ...props } })).wrapper
}

describe('TimelineMessage Markdown', () => {
  it('renders an AI message table as a table and keeps a user message as plain text', async () => {
    const ai = await mountMessage(turn(2, 'ai', `표입니다.\n\n${TABLE}`))
    const table = ai.get('[data-test="tl-md"] table')
    expect(table.findAll('th').map((th) => th.text())).toEqual(['이름', '값'])
    expect(table.findAll('tbody tr')).toHaveLength(2)

    const user = await mountMessage(turn(1, 'user', TABLE))
    expect(user.find('table').exists()).toBe(false)
    expect(user.find('[data-test="tl-md"]').exists()).toBe(false)
    expect(user.get('.tl-text').text()).toBe(TABLE)
  })

  it('shows raw HTML in an AI message as text (no element, no image, no unsafe link)', async () => {
    const wrapper = await mountMessage(turn(2, 'ai', '<img src=x onerror="alert(1)"> <script>alert(2)</script>\n\n[x](javascript:alert(3)) ![i](https://e.x/i.png)'))
    const md = wrapper.get('[data-test="tl-md"]')
    expect(md.find('img').exists()).toBe(false)
    expect(md.find('script').exists()).toBe(false)
    expect(md.find('a').exists()).toBe(false)
    expect(md.text()).toContain('<script>alert(2)</script>')
  })

  it('copies only the code of the pressed block and resets its button afterwards', async () => {
    const clock = fakeClock()
    const clipboard = clipboardFake()
    const wrapper = await mountMessage(turn(2, 'ai', TWO_CODES))
    const buttons = wrapper.findAll('[data-test="tl-md"] .code-copy-btn')
    expect(buttons).toHaveLength(2)
    await buttons[1].trigger('click')
    await settle()
    expect(clipboard.writes).toEqual(['echo "second"'])
    expect(buttons[1].text()).toBe('✓')
    expect(buttons[1].classes()).toContain('code-copy-btn--copied')
    expect(buttons[0].text()).toBe('⧉')

    await buttons[0].trigger('click')
    await settle()
    expect(clipboard.writes[1]).toBe('const a = 1 < 2')

    await clock.advance(COPY_FLASH_MS)
    expect(buttons.map((b) => b.text())).toEqual(['⧉', '⧉'])
    expect(clock.pending()).toBe(0)
  })

  it('copies the whole message as written (Markdown source), on both sides', async () => {
    const clipboard = clipboardFake()
    const aiBody = `${TABLE}\n\n${TWO_CODES}`
    const ai = await mountMessage(turn(2, 'ai', aiBody))
    await ai.get('[data-test="tl-copy"]').trigger('click')
    await settle()
    expect(clipboard.writes[0]).toBe(aiBody)
    expect(ai.get('[data-test="tl-copy"]').attributes('data-state')).toBe('done')
    expect(ai.get('[data-test="tl-copy"]').attributes('aria-label')).toBe(String(i18n.global.t('gui.conversation.message.copied')))
    expect(ai.get('[role="status"]').text()).toBe(String(i18n.global.t('gui.conversation.message.copied')))

    const user = await mountMessage(turn(1, 'user', '  줄 하나\n줄 둘  '))
    await user.get('[data-test="tl-copy"]').trigger('click')
    await settle()
    expect(clipboard.writes[1]).toBe('  줄 하나\n줄 둘  ')
    clipboard.rejectNext()
    await user.get('[data-test="tl-copy"]').trigger('click')
    await settle()
    expect(user.get('[data-test="tl-copy"]').attributes('data-state')).toBe('failed')
    expect(user.get('[data-test="tl-copy"]').text()).toBe('✕')
  })

  it('keeps the copy button inside the meta line next to the time', async () => {
    const wrapper = await mountMessage(turn(2, 'ai', 'hi'))
    const meta = wrapper.get('.tl-meta')
    expect(meta.find('[data-test="tl-copy"]').exists()).toBe(true)
    expect(meta.findAll('*').map((n) => n.classes()).flat()).toEqual(expect.arrayContaining(['tl-time', 'tl-copy']))
    expect((await mountMessage(turn(3, 'ai', ''))).find('[data-test="tl-copy"]').exists()).toBe(false)
  })

  it('drops a copy result that arrives after the body changed', async () => {
    const clock = fakeClock()
    clipboardFake()
    const wrapper = await mountMessage(turn(2, 'ai', '```\nold\n```'))
    // Both presses are made before any result can arrive, then the body changes.
    void wrapper.get('[data-test="tl-copy"]').trigger('click')
    void wrapper.get('.code-copy-btn').trigger('click')
    await wrapper.setProps({ turn: turn(2, 'ai', '```\nnew body\n```') })
    await settle()
    expect(wrapper.get('[data-test="tl-copy"]').attributes('data-state')).toBe('idle')
    expect(wrapper.get('.code-copy-btn').text()).toBe('⧉')
    expect(wrapper.get('[data-test="tl-md"] code').text()).toBe('new body')
    expect(clock.pending()).toBe(0)
  })

  it('leaves no timer and no late update when unmounted during or after a copy', async () => {
    const clock = fakeClock()
    clipboardFake()
    const inFlight = await mountMessage(turn(2, 'ai', 'a'))
    void inFlight.get('[data-test="tl-copy"]').trigger('click')
    inFlight.unmount()
    await settle()
    expect(clock.pending()).toBe(0)

    const flashing = await mountMessage(turn(3, 'ai', '```\nx\n```'))
    await flashing.get('[data-test="tl-copy"]').trigger('click')
    await flashing.get('.code-copy-btn').trigger('click')
    await settle()
    expect(clock.pending()).toBe(2)
    flashing.unmount()
    expect(clock.pending()).toBe(0)
  })

  it('reports only the latest of quick repeated clicks, with one reset timer', async () => {
    const clock = fakeClock()
    const clipboard = clipboardFake()
    const wrapper = await mountMessage(turn(2, 'ai', 'body'))
    const button = wrapper.get('[data-test="tl-copy"]')
    // The first copy succeeds slowly; the second one is refused and answers sooner. The older result must not replace it.
    void button.trigger('click')
    clipboard.rejectNext()
    void button.trigger('click')
    await settle()
    expect(button.attributes('data-state')).toBe('failed')
    // The denied Clipboard API falls back to selecting a temporary textarea; flush the browser's selection events.
    await clock.advance(0)
    expect(clock.pending()).toBe(1)
    await clock.advance(COPY_FLASH_MS)
    expect(button.attributes('data-state')).toBe('idle')
  })

  it('follows the language for the code copy label and the whole copy label', async () => {
    const wrapper = await mountMessage(turn(2, 'ai', '```\nx\n```'))
    expect(wrapper.get('.code-copy-btn').attributes('aria-label')).toBe('코드 복사')
    expect(wrapper.get('[data-test="tl-copy"]').attributes('aria-label')).toBe('원문 복사')
    i18n.global.locale.value = 'en'
    await settle()
    expect(wrapper.get('.code-copy-btn').attributes('aria-label')).toBe('Copy code')
    expect(wrapper.get('[data-test="tl-copy"]').attributes('aria-label')).toBe('Copy original text')
    i18n.global.locale.value = 'ja'
    await settle()
    expect(wrapper.get('.code-copy-btn').attributes('aria-label')).toBe('コードをコピー')
  })

  it('copies exactly once per click after a remount (re-entry)', async () => {
    const clipboard = clipboardFake()
    const first = await mountMessage(turn(2, 'ai', '```\nx\n```'))
    first.unmount()
    const again = await mountMessage(turn(2, 'ai', '```\nx\n```'))
    await again.get('[data-test="tl-copy"]').trigger('click')
    await again.get('.code-copy-btn').trigger('click')
    await settle()
    expect(clipboard.writes).toEqual(['```\nx\n```', 'x'])
  })
})
