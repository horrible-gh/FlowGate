import { describe, expect, it, onTestFinished } from 'vitest'
import i18n from '@shared/i18n'
import { issueChatMention } from '@/features/conversation/api'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { openPanel } from '@testkit/seed/features/conversation/recoveryPanel'
import { settle } from '@testkit/time/settle'

const ARCHIVED = 'The group is archived; restore it before creating a chat.'
const MENTION = 'POST /api/v1/token/issue'

/** The panel over a source whose mention comes from the real request module; the language starts as `locale`. */
async function openMentionPanel(locale: 'ko' | 'ja' | 'en') {
  const panel = await openPanel(
    { chats: [{ id: 'p.m.0001.0002-CH', title: '빌드 확인', updatedAt: new Date().toISOString() }] },
    { overrides: { issueChatMention }, locale },
  )
  onTestFinished(() => { i18n.global.locale.value = 'ko' })
  return panel
}

/** The person opens the composer's more menu and copies the mention. */
async function copyMention(panel: Awaited<ReturnType<typeof openMentionPanel>>) {
  await panel.wrapper.find('[data-test="conv-more-btn"]').trigger('click')
  await panel.wrapper.find('[data-test="conv-copy-mention"]').trigger('click')
  await settle(2)
}

const noticeOf = (panel: Awaited<ReturnType<typeof openMentionPanel>>) => panel.wrapper.find('[data-test="conv-notice"]').text()

describe('the notice line of the conversation panel', () => {
  it.each([
    ['ko', '멘션을 만들지 못했습니다'],
    ['ja', 'メンションを作成できませんでした'],
    ['en', 'Could not create the mention'],
  ] as const)('shows the localized notice only for an answer without its mention (%s)', async (locale, label) => {
    apiFake.on(MENTION, apiFake.ok({}))
    const panel = await openMentionPanel(locale)
    await copyMention(panel)
    expect(noticeOf(panel)).toContain(label)
    expect(noticeOf(panel)).not.toContain('(')
    expect(noticeOf(panel)).not.toMatch(/server returned/i)
  })

  it('moves an open notice to the new language and keeps a server diagnostic as it came', async () => {
    const route = apiFake.on(MENTION, apiFake.ok({}), httpError(409, { ok: false, error: { code: 'group_archived', message: ARCHIVED } }))
    const panel = await openMentionPanel('ko')
    await copyMention(panel)
    expect(noticeOf(panel)).toContain('멘션을 만들지 못했습니다')
    i18n.global.locale.value = 'ja'
    await settle()
    expect(noticeOf(panel)).toContain('メンションを作成できませんでした')
    expect(noticeOf(panel)).not.toContain('(')

    await copyMention(panel)
    expect(route.requests).toHaveLength(2)
    expect(noticeOf(panel)).toContain(`メンションを作成できませんでした (${ARCHIVED})`)
  })
})
