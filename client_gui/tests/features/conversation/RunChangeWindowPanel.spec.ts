import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { ConversationPanel } from '@/features/conversation'
import RunChangeWindow from '@/features/conversation/RunChangeWindow.vue'
import type { ConversationSession } from '@/features/conversation/conversationSession'
import type { ConversationSource } from '@/features/conversation/conversationSource'
import type { RunFileDiff } from '@/features/conversation/types'
import { exposed } from '@testkit/mount/exposed'
import { mountApp } from '@testkit/mount/mountApp'
import { serveIdlePanelRoutes } from '@testkit/seed/features/conversation/panelMount'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import {
  conversationRequestError,
  conversationTurn,
  createConversationSourceFake,
  type ConversationFakeData,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import { CHANGE_CHAT, OTHER_CHAT, PATH_A, PATH_B, changeActivity, replacedDiff } from '@testkit/seed/features/conversation/runChangeData'

// The real panel + modeless window + stored-diff renderer, with the in-memory conversation source.
let wrapper: VueWrapper | null = null
type Fake = ReturnType<typeof createConversationSourceFake>

const body = () => new DOMWrapper(document.body)
const windows = () => body().findAll('[data-test="rc-window"]')
const viewer = (runId = 'R1') => body().find(`[data-test="rc-window"][data-run-id="${runId}"]`)
const shell = (runId = 'R1') => new DOMWrapper(viewer(runId).element.closest('.ui-modeless-panel') as HTMLElement)
const row = (path: string, runId = 'R1') => viewer(runId).find(`[data-test="rc-window-file"][data-path="${path}"]`)
const panelFile = (path: string) => wrapper!.find(`[data-test="tl-change-file"][data-path="${path}"]`)
const session = () => exposed<{ session: ConversationSession }>(wrapper!).session
const diffReads = (fake: Fake) => fake.calls.filter((call) => call.method === 'fetchRunFileDiff').map((call) => call.args)

async function mountPanel(fake: Fake, locale: 'ko' | 'en' | 'ja' = 'ko') {
  serveIdlePanelRoutes()
  wrapper = (await mountApp(ConversationPanel, { props: { projectId: 'p', groupId: 'p.m.0001', source: fake.source }, locale })).wrapper
  await settle(2)
}

async function open(init: Partial<ConversationFakeData> = {}, overrides: Partial<ConversationSource> = {}, locale: 'ko' | 'en' | 'ja' = 'ko') {
  const fake = createConversationSourceFake({
    chats: [{ id: CHANGE_CHAT, title: 'A', updatedAt: null }, { id: OTHER_CHAT, title: 'B', updatedAt: null }],
    turns: {
      [CHANGE_CHAT]: [conversationTurn(5, 'user', 'fix'), conversationTurn(6, 'ai', 'fixed', null, { sourceRunId: 'R1' })],
      [OTHER_CHAT]: [],
    },
    activities: { [CHANGE_CHAT]: [changeActivity()], [OTHER_CHAT]: [] },
    diffs: { [`R1\n${PATH_A}`]: replacedDiff(), [`R1\n${PATH_B}`]: replacedDiff('R1', PATH_B, 'second\n') },
    ...init,
  }, overrides)
  await mountPanel(fake, locale)
  return fake
}

async function openCard(index = 0) {
  await waitUntil(() => wrapper!.findAll('[data-test="tl-change-open"]')[index])
  await wrapper!.findAll('[data-test="tl-change-open"]')[index].trigger('click')
  await settle()
}

function noInlineDiff() {
  expect(wrapper!.find('[data-test="conv-log"]').find('[data-test="rc-diff"]').exists()).toBe(false)
}

describe('modeless run changes', () => {
  it('opens without a parent listener, selects a clicked file, caches each file and keeps code out of the chat', async () => {
    const fake = await open()
    expect(diffReads(fake)).toEqual([])
    await openCard()
    expect(windows()).toHaveLength(1)
    expect(row(PATH_A).attributes('aria-pressed')).toBe('true')
    expect(viewer().find('[data-test="rc-diff-lines"]').text()).toContain('+new')
    await panelFile(PATH_B).trigger('click')
    await settle()
    expect(windows()).toHaveLength(1)
    expect(row(PATH_B).attributes('aria-pressed')).toBe('true')
    expect(viewer().text()).toContain('+second')
    await row(PATH_A).trigger('click')
    await settle()
    expect(diffReads(fake)).toEqual([[CHANGE_CHAT, 'R1', PATH_A], [CHANGE_CHAT, 'R1', PATH_B]])
    expect(fake.calls.some((call) => call.method === 'decideCommand')).toBe(false)
    noInlineDiff()
  })

  it('shows loading, deduplicates a repeated selection and keeps out-of-order file reads in their own slots', async () => {
    const first = deferred<RunFileDiff>()
    const second = deferred<RunFileDiff>()
    const fake = await open({}, { fetchRunFileDiff: (_chat, _run, path) => (path === PATH_A ? first.promise : second.promise) })
    await panelFile(PATH_A).trigger('click')
    expect(viewer().find('[data-test="rc-diff-loading"]').exists()).toBe(true)
    await panelFile(PATH_A).trigger('click')
    expect(diffReads(fake)).toHaveLength(1)
    await row(PATH_B).trigger('click')
    second.resolve(replacedDiff('R1', PATH_B, 'B wins\n'))
    await settle()
    first.resolve(replacedDiff('R1', PATH_A, 'A late\n'))
    await settle()
    expect(viewer().text()).toContain('+B wins')
    expect(viewer().text()).not.toContain('A late')
    await row(PATH_A).trigger('click')
    expect(viewer().text()).toContain('+A late')
    expect(diffReads(fake)).toHaveLength(2)
    noInlineDiff()
  })

  it.each([404, 409])('shows a %s read failure in the window and retries without a chat notice', async (status) => {
    const fake = await open()
    fake.once('fetchRunFileDiff', async () => { throw conversationRequestError(status, 'not available') })
    await openCard()
    expect(viewer().find('[data-test="rc-diff-error"]').exists()).toBe(true)
    expect(wrapper!.find('[data-test="conv-notice"]').exists()).toBe(false)
    await viewer().find('[data-test="rc-window-retry"]').trigger('click')
    await settle()
    expect(viewer().find('[data-test="rc-diff-lines"]').exists()).toBe(true)
    expect(diffReads(fake)).toHaveLength(2)
    noInlineDiff()
  })

  it.each(['empty', 'unchanged', 'binary', 'too_large', 'long'] as const)('renders the %s diff state', async (kind) => {
    const answer = replacedDiff()
    if (kind === 'empty') { answer.old.content = ''; answer.new.content = '' }
    if (kind === 'unchanged') answer.new.content = answer.old.content
    if (kind === 'binary') { answer.new.binary = true; answer.new.content = null }
    if (kind === 'too_large') { answer.new.truncated = true; answer.new.content = null }
    if (kind === 'long') { answer.old.content = ''; answer.new.content = Array.from({ length: 2501 }, (_, i) => `line ${i}`).join('\n') }
    await open({ activities: { [CHANGE_CHAT]: [changeActivity('R1', [PATH_A])] }, diffs: { [`R1\n${PATH_A}`]: answer } })
    await openCard()
    expect(viewer().findAll('[data-test="rc-window-file"]')).toHaveLength(1)
    if (kind === 'empty' || kind === 'unchanged') expect(viewer().find('[data-test="rc-diff-empty"]').exists()).toBe(true)
    else if (kind === 'long') {
      expect(viewer().findAll('.rc-diff-line')).toHaveLength(2000)
      expect(viewer().find('[data-test="rc-diff-more"]').text()).toContain('501')
    } else expect(viewer().find('[data-test="rc-diff-unavailable"]').text()).toBe(i18n.global.t(`gui.conversation.diff.${kind}`))
    noInlineDiff()
  })

  it('keeps separate windows and stored content for run cards, even for the same path', async () => {
    const first = changeActivity('R1', [PATH_A], 6)
    const second = changeActivity('R2', [PATH_A], 8)
    first.createdAt = '2026-10-06T09:00:00Z'
    second.createdAt = '2026-10-06T08:00:00Z'
    const fake = await open({
      turns: { [CHANGE_CHAT]: [conversationTurn(5, 'user', 'fix'), conversationTurn(6, 'ai', 'first', null, { sourceRunId: 'R1' }),
        conversationTurn(7, 'user', 'tests?'), conversationTurn(8, 'ai', 'second', null, { sourceRunId: 'R2' })] },
      activities: { [CHANGE_CHAT]: [second, first] },
      diffs: { [`R1\n${PATH_A}`]: replacedDiff('R1', PATH_A, 'run one\n'), [`R2\n${PATH_A}`]: replacedDiff('R2', PATH_A, 'run two\n') },
    })
    const activitiesBefore = JSON.stringify(fake.data.activities[CHANGE_CHAT])
    const keys = session().timeline.value.filter((item) => item.kind !== 'boundary').map((item) => item.key)
    expect(keys).toEqual(['turn:5', 'turn:6', 'change:R1', 'turn:7', 'turn:8', 'change:R2'])
    await openCard(0)
    await openCard(1)
    expect(windows()).toHaveLength(2)
    expect(viewer('R1').text()).toContain('+run one')
    expect(viewer('R2').text()).toContain('+run two')
    const z2 = Number((shell('R2').element as HTMLElement).style.zIndex)
    await shell('R1').find('[data-modeless-action="minimize"]').trigger('click')
    await openCard(0)
    expect(shell('R1').classes()).not.toContain('is-minimized')
    expect(Number((shell('R1').element as HTMLElement).style.zIndex)).toBeGreaterThan(z2)
    expect(diffReads(fake)).toHaveLength(2)
    expect(JSON.stringify(fake.data.activities[CHANGE_CHAT])).toBe(activitiesBefore)
    await shell('R1').find('[data-modeless-action="close"]').trigger('click')
    expect(viewer('R1').exists()).toBe(false)
    expect(viewer('R2').exists()).toBe(true)
    expect(session().timeline.value.filter((item) => item.kind !== 'boundary').map((item) => item.key)).toEqual(keys)
    noInlineDiff()
  })

  it('does not close on outside clicks, focus or a browser tab visibility change; Esc only inside closes it', async () => {
    await open()
    await openCard()
    const input = wrapper!.find('[data-test="conv-input"]').element as HTMLTextAreaElement
    input.focus()
    input.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    input.click()
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    document.dispatchEvent(new Event('visibilitychange'))
    document.dispatchEvent(new Event('visibilitychange'))
    window.dispatchEvent(new Event('focus'))
    await settle()
    expect(windows()).toHaveLength(1)
    expect(document.activeElement).toBe(input)
    expect(body().find('.ui-modal-backdrop').exists()).toBe(false)
    await shell().trigger('keydown', { key: 'Escape' })
    expect(windows()).toHaveLength(0)
  })

  it('keeps the viewer when a mounted tool pane is hidden and shown by v-show', async () => {
    const fake = await open()
    await openCard()
    const pane = wrapper!.element as HTMLElement
    pane.style.display = 'none' // DesignerRightDock retains mounted tools with v-show.
    await settle()
    expect(wrapper!.isVisible()).toBe(false)
    expect(viewer().isVisible()).toBe(true) // Teleport remains a separate, usable window.
    pane.style.display = ''
    await settle()
    expect(windows()).toHaveLength(1)
    expect(diffReads(fake)).toHaveLength(1)
  })

  it('discards closed-window answers even if the same run and file are immediately reopened', async () => {
    const fake = await open()
    const oldRead = deferred<RunFileDiff>()
    fake.once('fetchRunFileDiff', () => oldRead.promise)
    await panelFile(PATH_A).trigger('click')
    await shell().find('[data-modeless-action="close"]').trigger('click')
    await panelFile(PATH_A).trigger('click')
    await settle()
    oldRead.resolve(replacedDiff('R1', PATH_A, 'obsolete\n'))
    await settle()
    expect(windows()).toHaveLength(1)
    expect(viewer().text()).toContain('+new')
    expect(viewer().text()).not.toContain('obsolete')
  })

  it('clears windows on A -> B -> A, rejects delayed reads, and recreates no windows on a page/panel remount', async () => {
    const fake = await open()
    const oldRead = deferred<RunFileDiff>()
    fake.once('fetchRunFileDiff', () => oldRead.promise)
    await panelFile(PATH_A).trigger('click')
    const oldSession = session()
    const b = oldSession.selectChat(OTHER_CHAT)
    const a = oldSession.selectChat(CHANGE_CHAT)
    await Promise.all([a, b])
    await settle()
    expect(windows()).toHaveLength(0)
    await openCard()
    oldRead.resolve(replacedDiff('R1', PATH_A, 'old chat lifetime\n'))
    await settle()
    expect(viewer().text()).not.toContain('old chat lifetime')
    expect(viewer().text()).toContain('+new')
    wrapper!.unmount()
    wrapper = null
    expect(windows()).toHaveLength(0)
    await mountPanel(fake) // browser reload / a tool-tab unmount starts a fresh panel lifetime
    expect(windows()).toHaveLength(0)
    expect(wrapper!.findAll('[data-test="tl-change"]')).toHaveLength(1)
    noInlineDiff()
  })

  it('closes on new-chat draft and scope change, but same-chat catch-up keeps the window', async () => {
    await open()
    await openCard()
    await session().selectChat(CHANGE_CHAT)
    expect(windows()).toHaveLength(1)
    session().startDraft()
    await settle()
    expect(windows()).toHaveLength(0)
    await session().selectChat(CHANGE_CHAT)
    await openCard()
    await wrapper!.setProps({ groupId: null })
    await settle()
    expect(windows()).toHaveLength(0)
  })

  it('shows no card, window or diff request when there are no recorded changes', async () => {
    const fake = await open({ activities: { [CHANGE_CHAT]: [] } })
    expect(wrapper!.find('[data-test="tl-change"]').exists()).toBe(false)
    expect(windows()).toHaveLength(0)
    expect(diffReads(fake)).toEqual([])
    noInlineDiff()
  })

  it('handles an empty file list without requesting a made-up diff', async () => {
    const fake = createConversationSourceFake()
    wrapper = (await mountApp(RunChangeWindow, {
      props: { chatId: CHANGE_CHAT, activity: changeActivity('R1', []), index: 0, requestVersion: 0, loadDiff: fake.source.fetchRunFileDiff },
    })).wrapper
    await settle()
    expect(viewer().find('[data-test="rc-window-empty"]').exists()).toBe(true)
    expect(diffReads(fake)).toEqual([])
  })

  it('rejects a response for another run or path instead of displaying its code', async () => {
    const fake = await open()
    fake.once('fetchRunFileDiff', async () => replacedDiff('wrong', PATH_A, 'foreign run\n'))
    await openCard()
    expect(viewer().find('[data-test="rc-diff-error"]').exists()).toBe(true)
    expect(viewer().text()).not.toContain('foreign run')
    fake.once('fetchRunFileDiff', async () => replacedDiff('R1', PATH_B, 'foreign file\n'))
    await viewer().find('[data-test="rc-window-retry"]').trigger('click')
    await settle()
    expect(viewer().find('[data-test="rc-diff-error"]').exists()).toBe(true)
    expect(viewer().text()).not.toContain('foreign file')
  })

  it.each(['ko', 'en', 'ja'] as const)('uses the %s window title and shared diff wording', async (locale) => {
    await open({}, {}, locale)
    await openCard()
    expect(viewer().attributes('aria-label')).toBe(i18n.global.t('gui.conversation.change.window_title', { run: 'R1' }))
    expect(shell().find('.ui-modeless-title').text()).not.toContain('gui.conversation')
  })
})
