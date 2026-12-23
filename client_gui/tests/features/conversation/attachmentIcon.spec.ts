import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { serveComposerReplies } from '@testkit/seed/features/conversation/composerReplies'
import { mountComposer } from '@testkit/seed/features/conversation/composerQuickRowHarness'
import { LINE_ICON_PATHS } from '@/components/ui/LineIcon.vue'
import { toAttachmentActivity, toAttachmentGroups } from '@/features/conversation/api'
import ConversationTimeline from '@/features/conversation/ConversationTimeline.vue'

// one shared paperclip line icon (LineIcon `paperclip`) for the chat input's attachments button and
// the chat's line of AI attachment requests — no 📎 emoji left in either, and no second copy of the SVG path.
const RAW = { request_id: 'aur_0123456789abcdef01234567', status: 'pending', filename: 'report.md', size: 1, ai_run_id: 'run-1' }
const sharedPathData = () => LINE_ICON_PATHS.paperclip.match(/d="([^"]+)"/)![1]

async function mountLine() {
  const activity = toAttachmentActivity(toAttachmentGroups([{ id: 'run-1', run_id: 'run-1', pending: 1, requests: [RAW] }])[0])
  const { wrapper } = await mountApp(ConversationTimeline, {
    props: { items: [{ kind: 'attachments', key: activity.id, activity }], status: 'ready', hasMoreBefore: false, loadingOlder: false, deciding: [], emptyText: '', chatId: 'c' },
  })
  return wrapper.get('[data-test="tl-file-requests"]')
}

describe('shared paperclip icon', () => {
  it('is part of the shared line icon set', () => {
    expect(LINE_ICON_PATHS.paperclip).toMatch(/^<path d="[^"]+"\/>$/)
  })

  it('heads the line of AI attachment requests with a line icon, not an emoji', async () => {
    const head = await mountLine()
    expect(head.text()).not.toContain('📎')
    const icon = head.find('svg')
    expect(icon.exists()).toBe(true)
    expect(icon.attributes('data-icon')).toBe('paperclip')
    expect(icon.attributes('aria-hidden')).toBe('true')
    expect(head.text()).toContain('첨부 승인 대기 · 1건')
  })

  it('is drawn through LineIcon in both places, with no emoji and the shared path in each', async () => {
    const d = sharedPathData()
    serveComposerReplies([])
    const composer = await mountComposer()
    await settle(3)
    const attach = composer.get('[data-test="conv-attachments"]')
    expect(attach.text()).not.toContain('📎')
    expect(attach.get('svg').attributes('data-icon')).toBe('paperclip')
    expect(attach.get('svg path').attributes('d')).toBe(d)
    const line = await mountLine()
    expect(line.text()).not.toContain('📎')
    expect(line.get('svg path').attributes('d')).toBe(d)
  })
})
