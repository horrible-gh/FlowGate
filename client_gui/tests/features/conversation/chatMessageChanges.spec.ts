import { describe, expect, it } from 'vitest'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { chatEventRefresh } from '@/features/conversation/conversationEvents'
import { FULL_CHAT_REFRESH } from '@/features/conversation/conversationSession'
import ComposerSettings from '@/features/conversation/ComposerSettings.vue'
import TimelineMessage from '@/features/conversation/TimelineMessage.vue'
import { mergeTurns } from '@/features/conversation/timeline'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

const turn = { seq: 1, speaker: 'user', participantKey: 'user:me', body: 'original', createdAt: null, messageVersion: 1 }

describe('message changes', () => {
  it('a deletion wins over a late original page', () => {
    const deleted = { ...turn, body: '', messageVersion: 2, deletedAt: 'now' }
    expect(mergeTurns([turn], [deleted])[0]).toEqual(deleted)
    expect(mergeTurns([deleted], [turn])[0]).toEqual(deleted)
  })

  it('offers inline edits only to the author and retains failed drafts', async () => {
    const { wrapper: w } = await mountApp(TimelineMessage, { props: { turn, pending: false, failed: false, myParticipantKey: 'user:other' } })
    expect(w.find('[data-test="tl-more"]').exists()).toBe(false)
    await w.setProps({ myParticipantKey: 'user:me' })
    await w.get('[data-test="tl-more"]').trigger('click')
    await w.get('[data-test="tl-edit"]').trigger('click')
    await w.get('[data-test="tl-edit-input"]').setValue('edited')
    await w.get('[data-test="tl-mutate-save"]').trigger('click')
    const [seq, body, done] = w.emitted('mutate')![0] as [number, string, (ok: boolean, error?: string) => void]
    expect([seq, body]).toEqual([1, 'edited'])
    done(false, 'conflict')
    await settle()
    expect(w.text()).toContain('conflict')
    expect(w.find('[data-test="tl-edit-input"]').exists()).toBe(true)
    await w.setProps({ turn: { ...turn, body: '', messageVersion: 2, deletedAt: 'now' } })
    expect(w.find('[data-test="tl-copy"]').exists()).toBe(false)
    expect(w.find('[data-test="tl-deleted"]').exists()).toBe(true)
  })

  it('edits at full width with Ctrl+Enter to save and Esc to cancel; a deletion asks with a red 삭제', async () => {
    const { wrapper: w } = await mountApp(TimelineMessage, { props: { turn, pending: false, failed: false, myParticipantKey: 'user:me' } })
    await w.get('[data-test="tl-more"]').trigger('click')
    await w.get('[data-test="tl-edit"]').trigger('click')
    await settle()
    expect(w.get('.tl-bubble').classes()).toContain('is-editing')
    expect(w.get('[data-test="tl-mutate-save"]').classes()).toContain('ui-btn--primary')
    expect(w.get('[data-test="tl-mutate-cancel"]').classes()).toContain('ui-btn--secondary')
    // 취소 comes before 저장.
    expect(w.findAll('.tl-edit-actions button').map((b) => b.attributes('data-test'))).toEqual(['tl-mutate-cancel', 'tl-mutate-save'])
    await w.get('[data-test="tl-edit-input"]').trigger('keydown', { key: 'Escape' })
    expect(w.find('[data-test="tl-edit-input"]').exists()).toBe(false)
    expect(w.get('.tl-bubble').classes()).not.toContain('is-editing')

    await w.get('[data-test="tl-more"]').trigger('click')
    await w.get('[data-test="tl-edit"]').trigger('click')
    await w.get('[data-test="tl-edit-input"]').setValue('by keys')
    await w.get('[data-test="tl-edit-input"]').trigger('keydown', { key: 'Enter' })
    expect(w.emitted('mutate')).toBeUndefined()
    await w.get('[data-test="tl-edit-input"]').trigger('keydown', { key: 'Enter', ctrlKey: true })
    const [seq, body, done] = w.emitted('mutate')![0] as [number, string, (ok: boolean, error?: string) => void]
    expect([seq, body]).toEqual([1, 'by keys'])
    done(true)
    await settle()
    expect(w.find('[data-test="tl-edit-input"]').exists()).toBe(false)

    await w.get('[data-test="tl-more"]').trigger('click')
    await w.get('[data-test="tl-delete"]').trigger('click')
    const remove = w.get('[data-test="tl-mutate-save"]')
    expect(remove.classes()).toContain('ui-btn--danger')
    expect(remove.text()).not.toBe(w.get('[data-test="tl-mutate-cancel"]').text())
    expect(w.get('.tl-bubble').classes()).not.toContain('is-editing')
    // Opened from the menu, the focus lands on 취소 so Esc closes the deletion without deleting.
    await settle()
    const cancel = w.get('[data-test="tl-mutate-cancel"]')
    expect(document.activeElement).toBe(cancel.element)
    await cancel.trigger('keydown', { key: 'Escape' })
    expect(w.find('[data-test="tl-edit-box"]').exists()).toBe(false)
    expect(w.emitted('mutate')).toHaveLength(1)
  })

  it('preserves old custom 30 while the hybrid starts at 5', async () => {
    const { wrapper: w } = await mountApp(ComposerSettings, {
      props: { settings: { ...DEFAULT_CHAT_SETTINGS, contextMode: 'recent', contextTurns: 30 }, saving: false, hasProviders: true },
    })
    await w.get('[data-test="conv-settings-btn"]').trigger('click')
    expect((w.get('[data-test="conv-setting-context"]').element as HTMLSelectElement).value).toBe('custom')
    await w.get('[data-test="conv-setting-context"]').setValue('checkpoint_recent')
    expect((w.get('[data-test="conv-setting-turns"]').element as HTMLInputElement).value).toBe('5')
    // The pick is saved at once; there is no save button.
    expect(w.emitted('save')![0][0]).toMatchObject({ context_mode: 'checkpoint_recent', checkpoint_max_turns: 5 })
    expect(w.emitted('save')![0][0]).not.toHaveProperty('context_turns')
  })
})

it('changed events and reconnects refresh already visible revisions', () => {
  const target = { projectId: 'p', groupId: 'p.m.1', chatId: 'p.m.1.1-CH' }
  expect(chatEventRefresh({ type: 'conversation_turn_appended', groupId: target.groupId, docId: target.chatId, payload: { changed: true } }, target)).toEqual({ turns: true, revised: true })
  expect(FULL_CHAT_REFRESH.revised).toBe(true)
})
