import { describe, expect, it } from 'vitest'
import { defineComponent, h, vShow, withDirectives } from 'vue'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { chatEventRefresh } from '@/features/conversation/conversationEvents'
import { FULL_CHAT_REFRESH } from '@/features/conversation/conversationSession'
import ComposerSettings from '@/features/conversation/ComposerSettings.vue'
import TimelineCommands from '@/features/conversation/TimelineCommands.vue'
import TimelineMessage from '@/features/conversation/TimelineMessage.vue'
import { groupCommands, type CommandGroup } from '@/features/conversation/commandGroup'
import { mergeTurns } from '@/features/conversation/timeline'
import type { CommandRequestActivity } from '@/features/conversation/types'
import FileExplorerToolbar from '@/features/files/FileExplorerToolbar.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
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

  it('saves an empty text only on a message with images', async () => {
    const image = { imageId: 'img_1', mediaType: 'image/png', size: 1, width: 1, height: 1, url: '/api/v1/flows/f/message-images/img_1/content' }
    apiFake.on('GET /api/v1/flows/f/message-images/:image/content', apiFake.ok(new Blob(['x'], { type: 'image/png' })))
    const { wrapper: w } = await mountApp(TimelineMessage, { props: { turn, pending: false, failed: false, myParticipantKey: 'user:me' } })
    await w.get('[data-test="tl-more"]').trigger('click')
    await w.get('[data-test="tl-edit"]').trigger('click')
    const input = w.get('[data-test="tl-edit-input"]')
    await input.setValue('')
    expect(w.get('[data-test="tl-mutate-save"]').attributes('disabled')).toBeDefined()
    await input.trigger('keydown', { key: 'Enter', ctrlKey: true })
    expect(w.emitted('mutate')).toBeUndefined()
    await w.setProps({ turn: { ...turn, images: [image] } })
    expect(w.get('[data-test="tl-mutate-save"]').attributes('disabled')).toBeUndefined()
    await input.trigger('keydown', { key: 'Enter', ctrlKey: true })
    expect(w.emitted('mutate')![0].slice(0, 2)).toEqual([1, ''])
  })

  it('edits at full width with Ctrl+Enter to save and Esc to cancel; a deletion asks with a red Delete button', async () => {
    const { wrapper: w } = await mountApp(TimelineMessage, { props: { turn, pending: false, failed: false, myParticipantKey: 'user:me' } })
    await w.get('[data-test="tl-more"]').trigger('click')
    await w.get('[data-test="tl-edit"]').trigger('click')
    await settle()
    expect(w.get('.tl-bubble').classes()).toContain('is-editing')
    expect(w.get('[data-test="tl-mutate-save"]').classes()).toContain('ui-btn--primary')
    expect(w.get('[data-test="tl-mutate-cancel"]').classes()).toContain('ui-btn--secondary')
    // Cancel comes before Save.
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
    // Opened from the menu, the focus lands on Cancel so Esc closes the deletion without deleting.
    await settle()
    const cancel = w.get('[data-test="tl-mutate-cancel"]')
    expect(document.activeElement).toBe(cancel.element)
    await cancel.trigger('keydown', { key: 'Escape' })
    expect(w.find('[data-test="tl-edit-box"]').exists()).toBe(false)
    expect(w.emitted('mutate')).toHaveLength(1)
  })

  it('closes a deletion opened from the menu on Esc wherever the focus is, without deleting or any other Esc', async () => {
    const { wrapper: w } = await mountApp(TimelineMessage, { props: { turn, pending: false, failed: false, myParticipantKey: 'user:me' } })
    const reached: string[] = []
    const onDocKey = (event: KeyboardEvent) => reached.push(event.key)
    document.addEventListener('keydown', onDocKey)
    const pressEsc = (target: EventTarget, init: KeyboardEventInit = {}) => {
      const event = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true, ...init })
      target.dispatchEvent(event)
      return event
    }
    try {
      // Right after choosing Delete in the menu the focus is on BODY: Esc still closes the deletion, and the press stops there.
      await w.get('[data-test="tl-more"]').trigger('click')
      await w.get('[data-test="tl-delete"]').trigger('click')
      await settle()
      ;(document.activeElement as HTMLElement | null)?.blur()
      expect(document.activeElement).toBe(document.body)
      const esc = pressEsc(document.body)
      await settle()
      expect(esc.defaultPrevented).toBe(true)
      expect(w.find('[data-test="tl-edit-box"]').exists()).toBe(false)
      expect(w.emitted('mutate')).toBeUndefined()
      expect(reached).toEqual([])

      // While an IME composes, Esc is left alone.
      await w.get('[data-test="tl-more"]').trigger('click')
      await w.get('[data-test="tl-delete"]').trigger('click')
      await settle()
      ;(document.activeElement as HTMLElement | null)?.blur()
      pressEsc(document.body, { isComposing: true })
      await settle()
      expect(w.find('[data-test="tl-edit-box"]').exists()).toBe(true)

      // A dialog the deletion is not in (an image viewer, a modal) keeps its own Esc.
      const dialog = document.createElement('div')
      dialog.setAttribute('role', 'dialog')
      dialog.setAttribute('aria-modal', 'true')
      const inside = document.createElement('button')
      dialog.appendChild(inside)
      document.body.appendChild(dialog)
      reached.length = 0
      pressEsc(inside)
      await settle()
      dialog.remove()
      expect(w.find('[data-test="tl-edit-box"]').exists()).toBe(true)
      expect(reached).toEqual(['Escape'])

      reached.length = 0
      pressEsc(document.body)
      await settle()
      expect(w.find('[data-test="tl-edit-box"]').exists()).toBe(false)
      expect(reached).toEqual([])
      expect(w.emitted('mutate')).toBeUndefined()

      // Once the deletion is closed, Esc goes back to the rest of the screen.
      pressEsc(document.body)
      expect(reached).toEqual(['Escape'])
    } finally {
      document.removeEventListener('keydown', onDocKey)
    }
  })

  it('keeps the Esc of another message being edited, closes on the button of a command line, and leaves the File search Esc while the chat is hidden', async () => {
    const turnB = { ...turn, seq: 2, body: 'second' }
    const command: CommandRequestActivity = {
      kind: 'command', id: 'req-esc', runId: 'run-1', createdAt: null, command: 'npm test', cwd: 'client_gui', state: 'succeeded',
      startedAt: '2026-11-07T11:00:00Z', exitCode: 0, durationMs: 10, stdout: 'ok', stderr: '', stdoutTruncated: false, stderrTruncated: false,
    }
    const [group] = groupCommands([command]) as CommandGroup[]
    const mutated: number[] = []
    const search: boolean[] = []
    // The right Dock as it is built: the chat pane is only hidden (v-show) when another tab is shown, the File tool is beside it.
    const Dock = defineComponent({
      props: { chatShown: { type: Boolean, default: true } },
      setup: (props) => () => h('div', [
        withDirectives(h('div', { 'data-test': 'pane-conversation' }, [
          h('section', { class: 'conv-panel' }, [
            h(TimelineMessage, { 'data-msg': 'a', turn, pending: false, failed: false, myParticipantKey: 'user:me', onMutate: (seq: number) => mutated.push(seq) }),
            h(TimelineMessage, { 'data-msg': 'b', turn: turnB, pending: false, failed: false, myParticipantKey: 'user:me', onMutate: (seq: number) => mutated.push(seq) }),
            h(TimelineCommands, { group: group!, activeRunId: null, deciding: [] }),
          ]),
        ]), [[vShow, props.chatShown]]),
        h(FileExplorerToolbar, { query: 'abc', searchOpen: true, refreshing: false, 'onUpdate:searchOpen': (open: boolean) => search.push(open) }),
      ]),
    })
    const { wrapper: w } = await mountApp(Dock)
    const reached: string[] = []
    const onDocKey = (event: KeyboardEvent) => reached.push(event.key)
    document.addEventListener('keydown', onDocKey)
    const pressEsc = (target: EventTarget) => {
      const event = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
      target.dispatchEvent(event)
      return event
    }
    const msg = (name: string) => w.get(`[data-msg="${name}"]`)
    const openDeletion = async (name: string) => {
      await msg(name).get('[data-test="tl-more"]').trigger('click')
      await msg(name).get('[data-test="tl-delete"]').trigger('click')
      await settle()
    }
    try {
      // A's deletion and B's edit open at once: Esc in B's edit box cancels B's edit only, A's deletion stays.
      await openDeletion('a')
      await msg('b').get('[data-test="tl-more"]').trigger('click')
      await msg('b').get('[data-test="tl-edit"]').trigger('click')
      await settle()
      const input = msg('b').get('[data-test="tl-edit-input"]')
      expect(document.activeElement).toBe(input.element)
      const inEdit = pressEsc(input.element)
      await settle()
      expect(inEdit.defaultPrevented).toBe(true)
      expect(msg('b').find('[data-test="tl-edit-box"]').exists()).toBe(false)
      expect(msg('a').find('[data-test="tl-edit-box"]').exists()).toBe(true)
      expect(reached).toEqual([])

      // The list button of a command line focused (it opens a window beside the chat, no popup): Esc closes A's deletion,
      // nothing is deleted and no other Esc gets the press.
      const listButton = w.get('[data-test="tl-commands-open"]')
      ;(listButton.element as HTMLElement).focus()
      const onLine = pressEsc(listButton.element)
      await settle()
      expect(onLine.defaultPrevented).toBe(true)
      expect(msg('a').find('[data-test="tl-edit-box"]').exists()).toBe(false)
      expect(reached).toEqual([])
      expect(mutated).toEqual([])

      // Another message's ⋯ open with its trigger focused keeps that popup's Esc (the deletion stays).
      await openDeletion('a')
      await msg('b').get('[data-test="tl-more"]').trigger('click')
      const more = msg('b').get('[data-test="tl-more"]')
      expect(more.attributes('aria-expanded')).toBe('true')
      ;(more.element as HTMLElement).focus()
      pressEsc(more.element)
      await settle()
      expect(reached).toEqual(['Escape'])
      expect(msg('b').find('[data-test="tl-more-menu"]').exists()).toBe(false)
      expect(msg('a').find('[data-test="tl-edit-box"]').exists()).toBe(true)

      // The File tab shown: the chat is hidden with A's deletion still open. The File search's Esc closes the search, and
      // an Esc with the focus nowhere is not taken by the hidden chat either.
      reached.length = 0
      await w.setProps({ chatShown: false })
      const searchInput = w.get('[data-test="dfx-search-input"]')
      ;(searchInput.element as HTMLElement).focus()
      const inSearch = pressEsc(searchInput.element)
      await settle()
      expect(inSearch.defaultPrevented).toBe(true)
      expect(search).toEqual([false])
      ;(document.activeElement as HTMLElement | null)?.blur()
      const hidden = pressEsc(document.body)
      expect(hidden.defaultPrevented).toBe(false)
      expect(reached).toEqual(['Escape', 'Escape'])
      expect(msg('a').find('[data-test="tl-edit-box"]').exists()).toBe(true)

      // Back on the chat tab the deletion closes on Esc again, still without deleting.
      reached.length = 0
      await w.setProps({ chatShown: true })
      pressEsc(document.body)
      await settle()
      expect(msg('a').find('[data-test="tl-edit-box"]').exists()).toBe(false)
      expect(reached).toEqual([])
      expect(mutated).toEqual([])
    } finally {
      document.removeEventListener('keydown', onDocKey)
    }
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
