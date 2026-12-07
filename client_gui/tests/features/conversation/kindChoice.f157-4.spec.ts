import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import ConversationTimeline from '@/features/conversation/ConversationTimeline.vue'
import TimelineMessage from '@/features/conversation/TimelineMessage.vue'
import {
  kindChoiceCandidate,
  kindChoiceRowHtml,
  kindChoiceSuperseded,
  parseKindChoice,
  stripKindChoice,
} from '@/features/conversation/kindChoice'
import type { TimelineItem } from '@/features/conversation/timeline'
import { KIND_CHOICE_CONTEXT, type ConversationTurn, type KindChoiceGate, type KindChoiceHost } from '@/features/conversation/types'

// flowgate.v02test.0157 F157-4: the card kind choice row (📄요구사항 · 🐞버그 · 그대로) under the latest AI answer. The
// answer's last line `<!--fg-kind-choice doc="…" suggest="R|B|none"-->` is never shown; in its place the row is drawn
// while the answer is the latest one and no person's message follows it, and the container's host allows it.
registerAppMessages(i18n)

const DOC = 'flowgate.v02test.0157.0002-R'
const marker = (suggest: string, doc = DOC) => `<!--fg-kind-choice doc="${doc}" suggest="${suggest}"-->`
const answer = (suggest = 'B') => `버그로 판단했습니다: 원래 되어야 하는 저장이 안 됩니다.\n\n${marker(suggest)}`

const turn = (seq: number, speaker: 'user' | 'ai', body: string): ConversationTurn => ({
  seq, speaker, body, createdAt: '2026-12-06T09:00:00Z', displayName: speaker === 'ai' ? 'Claude' : null,
})
const item = (t: ConversationTurn): TimelineItem => ({ kind: 'message', key: `turn:${t.seq}`, turn: t, pending: false, failed: false, localId: null })

function hostOf(gate: KindChoiceGate = { shown: true, kind: 'R' }) {
  return {
    gate: vi.fn(async (_docId: string) => gate),
    change: vi.fn(async (_docId: string, _kind: 'R' | 'B') => ({ ok: true }) as const),
  } satisfies KindChoiceHost
}

const failed = vi.fn()
let wrappers: VueWrapper[] = []

function mountMessage(t: ConversationTurn, host: KindChoiceHost | null, props: Record<string, unknown> = {}) {
  const wrapper = mount(TimelineMessage, {
    props: { turn: t, pending: false, failed: false, kindChoice: true, ...props },
    attachTo: document.body,
    global: { plugins: [i18n], provide: { [KIND_CHOICE_CONTEXT]: { host: () => host, failed } } },
  })
  wrappers.push(wrapper)
  return wrapper
}

function mountTimeline(items: TimelineItem[], host: KindChoiceHost | null, props: Record<string, unknown> = {}) {
  const wrapper = mount(ConversationTimeline, {
    props: { items, status: 'ready', hasMoreBefore: false, loadingOlder: false, deciding: [], emptyText: '', chatId: 'chat-1', ...props },
    attachTo: document.body,
    global: { plugins: [i18n], provide: { [KIND_CHOICE_CONTEXT]: { host: () => host, failed } } },
  })
  wrappers.push(wrapper)
  return wrapper
}

const row = (wrapper: VueWrapper) => wrapper.find('[data-test="tl-kind-choice"]')

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  failed.mockReset()
})

afterEach(() => {
  for (const wrapper of wrappers) wrapper.unmount()
  wrappers = []
})

describe('the marker (pure)', () => {
  it('reads the last line only: doc id and suggestion; an unknown suggestion emphasises nothing', () => {
    expect(parseKindChoice(answer('R'))).toEqual({ docId: DOC, suggest: 'R' })
    expect(parseKindChoice(`${answer('B')}\n\n`)).toEqual({ docId: DOC, suggest: 'B' })
    expect(parseKindChoice(`본문\n${marker('none')}`)).toEqual({ docId: DOC, suggest: 'none' })
    expect(parseKindChoice(`본문\n${marker('X')}`)).toEqual({ docId: DOC, suggest: 'none' })
    expect(parseKindChoice(`${marker('R')}\n이어지는 줄`)).toBeNull()
    expect(parseKindChoice(`본문\n${marker('R', 'bad id!')}`)).toBeNull()
    expect(parseKindChoice('본문')).toBeNull()
  })

  it('takes every marker line out of the text, and a marker still being written at the end', () => {
    expect(stripKindChoice(answer())).toBe('버그로 판단했습니다: 원래 되어야 하는 저장이 안 됩니다.')
    expect(stripKindChoice('본문\n<!--fg-kind-choice doc="a-R" sugg')).toBe('본문')
    expect(stripKindChoice('본문 그대로')).toBe('본문 그대로')
  })

  it('draws three buttons with data-fg-action, the suggestion emphasised, every text escaped', () => {
    const html = kindChoiceRowHtml({ docId: DOC, suggest: 'B' }, { group: '<g>', requirement: '요구사항', bug: '버그', keep: '그대로', suggested: 'AI' })
    const host = document.createElement('div')
    host.innerHTML = html
    const buttons = [...host.querySelectorAll('button')]
    expect(buttons.map((b) => b.textContent)).toEqual(['📄요구사항', '🐞버그', '그대로'])
    expect(buttons.map((b) => b.getAttribute('data-fg-action'))).toEqual(['kind-choice-r', 'kind-choice-b', 'kind-choice-keep'])
    expect(buttons.map((b) => b.classList.contains('is-suggested'))).toEqual([false, true, false])
    expect(host.querySelector('[role="group"]')?.getAttribute('aria-label')).toBe('<g>')
  })

  it('picks the latest AI answer when no person\'s message follows it', () => {
    const ai = item(turn(2, 'ai', answer()))
    expect(kindChoiceCandidate([item(turn(1, 'user', '채워 넣어')), ai])).toBe('turn:2')
    expect(kindChoiceCandidate([ai, item(turn(3, 'user', '다음'))])).toBeNull()
    expect(kindChoiceCandidate([ai, item(turn(3, 'ai', '마커 없는 답'))])).toBeNull()
    expect(kindChoiceCandidate([ai, item(turn(3, 'system', 'FlowGate'))])).toBe('turn:2')
    expect(kindChoiceSuperseded([ai, item(turn(3, 'user', '다음'))])).toEqual(['turn:2'])
  })
})

describe('the row in a message', () => {
  it('never shows the marker; without a host no row is drawn', async () => {
    const wrapper = mountMessage(turn(2, 'ai', answer()), null)
    await flushPromises()
    expect(wrapper.text()).not.toContain('fg-kind-choice')
    expect(wrapper.html()).not.toContain('fg-kind-choice doc')
    expect(row(wrapper).exists()).toBe(false)
  })

  it('draws the row when the host allows it, the suggestion emphasised', async () => {
    const host = hostOf()
    const wrapper = mountMessage(turn(2, 'ai', answer('B')), host)
    await flushPromises()
    expect(host.gate).toHaveBeenCalledWith(DOC)
    expect(row(wrapper).exists()).toBe(true)
    expect(wrapper.find('[data-test="tl-kind-choice-b"]').classes()).toContain('is-suggested')
    expect(wrapper.find('[data-test="tl-kind-choice-r"]').classes()).not.toContain('is-suggested')
    expect(wrapper.text()).not.toContain('fg-kind-choice')
  })

  it('draws nothing when the host refuses (a confirmed Flow, an AI run) or the timeline does not allow it here', async () => {
    const refused = mountMessage(turn(2, 'ai', answer()), hostOf({ shown: false, kind: 'R' }))
    const notHere = mountMessage(turn(2, 'ai', answer()), hostOf(), { kindChoice: false })
    const readOnly = mountMessage(turn(2, 'ai', answer()), hostOf(), { readOnly: true })
    await flushPromises()
    for (const wrapper of [refused, notHere, readOnly]) expect(row(wrapper).exists()).toBe(false)
  })

  it('🐞버그 switches the kind only, then closes the row', async () => {
    const host = hostOf({ shown: true, kind: 'R' })
    const wrapper = mountMessage(turn(2, 'ai', answer()), host)
    await flushPromises()
    await wrapper.find('[data-test="tl-kind-choice-b"]').trigger('click')
    await flushPromises()
    expect(host.change).toHaveBeenCalledWith(DOC, 'B')
    expect(wrapper.emitted('kind-choice-close')).toHaveLength(1)
  })

  it('a card that already has that kind is not switched; 그대로 only closes', async () => {
    const host = hostOf({ shown: true, kind: 'R' })
    const wrapper = mountMessage(turn(2, 'ai', answer()), host)
    await flushPromises()
    await wrapper.find('[data-test="tl-kind-choice-r"]').trigger('click')
    await wrapper.find('[data-test="tl-kind-choice-keep"]').trigger('click')
    await flushPromises()
    expect(host.change).not.toHaveBeenCalled()
    expect(wrapper.emitted('kind-choice-close')).toHaveLength(2)
  })

  it('a refusal shows the server code through the panel and keeps the row', async () => {
    const host = hostOf({ shown: true, kind: 'R' })
    host.change.mockResolvedValueOnce({ ok: false, code: 'decision_taken' } as never)
    const wrapper = mountMessage(turn(2, 'ai', answer()), host)
    await flushPromises()
    await wrapper.find('[data-test="tl-kind-choice-b"]').trigger('click')
    await flushPromises()
    expect(failed).toHaveBeenCalledWith('decision_taken')
    expect(wrapper.emitted('kind-choice-close')).toBeUndefined()
    expect(host.gate).toHaveBeenCalledTimes(2)
  })
})

describe('the row in the timeline', () => {
  it('only the latest AI answer with no person\'s message after it draws the row', async () => {
    const host = hostOf()
    const older = item(turn(1, 'ai', answer()))
    const latest = item(turn(3, 'ai', answer()))
    const wrapper = mountTimeline([older, item(turn(2, 'user', '다시')), latest], host)
    await flushPromises()
    expect(wrapper.findAll('[data-test="tl-kind-choice"]')).toHaveLength(1)
    expect(wrapper.find('[data-seq="3"] [data-test="tl-kind-choice"]').exists()).toBe(true)
  })

  it('a person\'s message removes the row for good; nothing while the AI or the Flow runs', async () => {
    const host = hostOf()
    const ai = item(turn(1, 'ai', answer()))
    const wrapper = mountTimeline([ai], host)
    await flushPromises()
    expect(row(wrapper).exists()).toBe(true)
    await wrapper.setProps({ items: [ai, item(turn(2, 'user', '계속'))] })
    await flushPromises()
    expect(row(wrapper).exists()).toBe(false)
    // the person's message is deleted later: the row does not come back.
    await wrapper.setProps({ items: [ai] })
    await flushPromises()
    expect(row(wrapper).exists()).toBe(false)

    const blocked = mountTimeline([item(turn(5, 'ai', answer()))], hostOf(), { kindChoiceBlocked: true })
    await flushPromises()
    expect(row(blocked).exists()).toBe(false)
  })

  it('그대로 closes the row and it is not drawn again', async () => {
    const wrapper = mountTimeline([item(turn(1, 'ai', answer()))], hostOf())
    await flushPromises()
    await wrapper.find('[data-test="tl-kind-choice-keep"]').trigger('click')
    await flushPromises()
    expect(row(wrapper).exists()).toBe(false)
  })
})
