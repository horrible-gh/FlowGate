<template>
  <!-- one user / AI message of the timeline. -->
  <div
    ref="rootEl"
    class="tl-msg"
    :class="[isUser ? 'tl-msg--user' : 'tl-msg--ai', { 'tl-msg--system': isSystem, 'is-pending': pending, 'is-failed': failed }]"
    data-test="tl-message"
    :data-speaker="isUser ? 'user' : isSystem ? 'system' : 'ai'"
    :data-seq="turn.seq || undefined"
  >
    <!-- While the message is edited the bubble takes the whole timeline width. -->
    <div class="tl-bubble" :class="{ 'is-editing': editing && !turn.deletedAt }">
      <div class="tl-meta">
        <span class="tl-speaker">
          <span class="tl-avatar" aria-hidden="true">{{ isUser ? '●' : isSystem ? '■' : '◆' }}</span>
          {{ isUser ? t('gui.conversation.message.user') : isSystem ? t('gui.conversation.message.system') : t('gui.conversation.message.ai') }}
        </span>
        <!-- the model name is a badge only; identity is participant_key. -->
        <!-- B: the bubble widens to show the whole name; only a line with no more room ends it in an ellipsis. -->
        <span v-if="!isUser && !isSystem && turn.displayName" class="tl-provider-slot">
          <span class="tl-provider" data-test="tl-provider" :title="turn.displayName">{{ turn.displayName }}</span>
        </span>
        <span v-if="pending" class="tl-time">{{ t('gui.conversation.message.sending') }}</span>
        <span v-else-if="turn.createdAt" class="tl-time" :title="turn.createdAt">{{ formatTimelineTime(turn.createdAt) }}</span>
        <!-- sent while the AI answered; answered right after the current answer. -->
        <span
          v-if="waiting && !pending"
          class="tl-waiting"
          data-test="tl-waiting"
          :title="t('gui.conversation.message.waiting_title')"
        >{{ t('gui.conversation.message.waiting') }}</span>
        <!-- a read chat's answer written while a card of the Flow ran (it may have read files
             the card was changing). -->
        <span
          v-if="!isUser && !isSystem && turn.observedDuringCardRun"
          class="tl-seen-during-run"
          data-test="tl-seen-during-run"
          :title="t('gui.conversation.message.seen_during_card_run_title')"
        >{{ t('gui.conversation.message.seen_during_card_run') }}</span>
        <!-- the message as written (Markdown source, not the rendered page), on both sides. -->
        <button
          v-if="turn.body && !turn.deletedAt"
          type="button"
          class="tl-copy"
          :class="copyState === 'idle' ? null : `is-${copyState}`"
          data-test="tl-copy"
          :data-state="copyState"
          :aria-label="copyLabel"
          :title="copyLabel"
          @click="copyBody"
        >{{ copyState === 'done' ? '✓' : copyState === 'failed' ? '✕' : '⧉' }}</button>
        <span v-if="copyState !== 'idle'" class="tl-sr" role="status">{{ copyLabel }}</span>
        <!-- the ⋯ menu ("체크포인트 사용" only, a stored message only): send from this message /
             from the next message / clear. -->
        <TimelineMessageMenu
          v-if="(canCheckpoint || canMutate) && turn.seq > 0 && !pending"
          class="tl-more"
          :seq="turn.seq"
          :kind="checkpointKind ?? null"
          :busy="checkpointBusy || mutating"
          :can-checkpoint="canCheckpoint"
          :can-mutate="canMutate"
          @edit="startEdit"
          @remove="startDelete"
          @checkpoint="(seq, kind) => (seq == null ? emit('checkpoint', null) : emit('checkpoint', seq, kind))"
        />
      </div>
      <!-- A person's own input stays plain text; an AI's message is Markdown (tables, code blocks with copy) rendered by
           the shared renderer in safe mode: raw HTML is shown as text, unsafe links and every image as text only. -->
      <div v-if="turn.deletedAt" class="tl-text" data-test="tl-deleted">{{ t('gui.conversation.message.deleted') }}</div>
      <!-- The edit box starts at 6 lines, grows with the text and scrolls inside from half
           the screen height; it opens with the caret at the end. Ctrl/⌘+Enter saves, Esc cancels. The shared buttons sit
           at the bottom right: Cancel (secondary) then Save (primary); deletion asks for confirmation with a red Delete button. -->
      <div v-else-if="editing || deleting" ref="editBox" class="tl-edit" :class="{ 'is-deleting': deleting }" data-test="tl-edit-box" @keydown="onEditKeydown">
        <textarea
          v-if="editing"
          ref="editInput"
          v-model="editText"
          class="tl-edit-input"
          data-test="tl-edit-input"
          rows="6"
          :disabled="mutating"
          @input="fitEditInput"
        />
        <span v-else class="tl-edit-question">{{ t('gui.conversation.message.delete_confirm') }}</span>
        <div class="tl-edit-actions">
          <Button size="sm" variant="secondary" :disabled="mutating" data-test="tl-mutate-cancel" @click="cancelMutation">{{ t('gui.conversation.cancel') }}</Button>
          <Button
            size="sm"
            :variant="deleting ? 'danger' : 'primary'"
            :loading="mutating"
            :disabled="editing && !canSaveEdit"
            data-test="tl-mutate-save"
            @click="saveMutation"
          >{{ deleting ? t('gui.conversation.message.remove') : t('gui.conversation.save') }}</Button>
        </div>
      </div>
      <!-- a message sent with quick messages shows only the typed text, and under it the
           quick message titles in row order in their kind colour (red Continuous / blue Once); hovering a title shows its text.
           A body without (well-formed) markers is shown as written. Copy / ⋯ edit keep using the body as written. -->
      <div v-else-if="isUser && quickView" class="tl-quick-msg" data-test="tl-quick-msg">
        <div v-if="quickView.text && quickTextHtml" class="tl-text" data-test="tl-user-text" @click.capture="onBodyClick" v-html="quickTextHtml" />
        <div v-else-if="quickView.text" class="tl-text" data-test="tl-user-text">{{ quickView.text }}</div>
        <div class="tl-quick-titles" data-test="tl-quick-titles">
          <span
            v-for="(item, index) in quickView.quick"
            :key="index"
            class="tl-quick-title"
            :class="item.kind === 'sticky' ? 'is-sticky' : 'is-once'"
            data-test="tl-quick-title"
            :data-kind="item.kind"
            :title="item.message"
          >{{ item.title || item.message.trim().slice(0, 12) }}</span>
        </div>
      </div>
      <!-- `[name](fg-attachment:<key>)` is drawn as a file chip (icon · name · size · ⬇) in a
           person's text as well as in an AI answer. A person's message is still plain text: only the chips are HTML,
           everything else is escaped (attachmentLinks.ts). Without such a link the text is shown exactly as before. -->
      <div v-else-if="isUser && userHtml" class="tl-text" data-test="tl-user-links" @click.capture="onBodyClick" v-html="userHtml" />
      <div v-else-if="isUser" class="tl-text">{{ turn.body }}</div>
      <div v-else class="tl-text tl-md" data-test="tl-md" @click.capture="onBodyClick" v-html="html" />
      <!-- A chip's ⬇ or name could not do its work (the download failed / the file is not in the attachment window). -->
      <p v-if="fileError" class="tl-note tl-note--failed" role="alert" data-test="tl-file-error">{{ fileError }}</p>
      <!-- The files the answer links, once more under it (preview / download / ZIP). -->
      <TimelineLinkedFiles v-if="!isUser && !turn.deletedAt && linkedFiles.length" :files="linkedFiles" />
      <!-- the message's images (thumbnails; one opens the original). -->
      <p v-if="mutationError" role="alert">{{ mutationError }}</p>
      <TimelineAudio v-if="!turn.deletedAt && turn.audio" :audio="turn.audio" />
      <!-- The long texts pasted into it come first, in the same wrapping row. -->
      <div v-if="!turn.deletedAt && turn.texts?.length" class="tl-atts">
        <TextChip v-for="text in turn.texts" :key="text.textId" :text="text" :read="() => fetchMessageText(text.url)" />
        <TimelineImages v-if="turn.images?.length" :images="turn.images" />
      </div>
      <TimelineImages v-else-if="!turn.deletedAt && turn.images?.length" :images="turn.images" />
      <!-- The work the strong edge level blocked in this answer, as text only, and the one press that allows it once.
           Only the person asked may press; anyone else sees the line and, once allowed, the state. -->
      <div v-if="edgeAllow" class="tl-edge" data-test="tl-edge-allow">
        <p class="tl-edge-text" data-test="tl-edge-text">{{ edgeText }}</p>
        <span v-if="edgeAllow.allowed" class="tl-edge-done" role="status" data-test="tl-edge-done">{{ t('gui.conversation.message.edge.allowed') }}</span>
        <button
          v-else-if="!!myParticipantKey && edgeAllow.participantKey === myParticipantKey"
          type="button"
          class="tl-edge-btn"
          data-test="tl-edge-once"
          :disabled="readOnly || edgeAllowBlocked"
          @click="emit('edge-allow', turn.seq)"
        >{{ t('gui.conversation.message.edge.allow_once') }}</button>
      </div>
      <p v-if="failed" class="tl-note tl-note--failed">
        <!-- No answer or a 5xx: when it is sent again, or that it was not sent (the reason is the tooltip). -->
        <span v-if="interrupted" data-test="tl-not-sent" :title="failureText || undefined">{{ notSentText }}</span>
        <template v-else>
          {{ t('gui.conversation.message.failed') }}
          <!-- A: the failure's short reason (class of the HTTP status, and the status). -->
          <span v-if="failureText" class="tl-failure" data-test="tl-failure" :data-reason="failure?.reason">{{ failureText }}</span>
        </template>
        <button v-if="!readOnly" type="button" class="tl-retry" data-test="tl-retry" @click="emit('retry')">{{ t('gui.conversation.retry') }}</button>
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { designerHidden } from '@/core/overlay/panes'
import { connectionLost } from '@shared/connectionStatus'
import Button from '../../components/ui/Button.vue'
import { copyToClipboard } from '../../core/interaction/clipboard'
import { createMarkdownRenderer } from '../../core/markdown/markdownRenderer'
import TimelineAudio from './TimelineAudio.vue'
import { fetchMessageText } from './api'
import TextChip from './TextChip.vue'
import TimelineImages from './TimelineImages.vue'
import TimelineLinkedFiles from './TimelineLinkedFiles.vue'
import TimelineMessageMenu from './TimelineMessageMenu.vue'
import {
  attachmentChipHtml,
  attachmentChipOf,
  attachmentKeyOf,
  linkedFilesOf,
  plainTextWithChips,
  useAttachmentLinkActions,
  type AttachmentChipLabels,
} from './attachmentLinks'
import { edgeAllowText } from './edgeAllow'
import { stripHiddenMarkers } from './hiddenMarkers'
import { KIND_CHOICE_ACTIONS, isKindChoiceAction, kindChoiceRowHtml, parseKindChoice, stripKindChoice, type KindChoiceAction, type KindChoiceLabels } from './kindChoice'
import { parseQuickBody } from './quickMessages/quickMarkup'
import { isInterruptedSendFailure } from './sessionOutbox'
import { formatTimelineTime } from './timeline'
import type { SendFailure } from './timeline'
import { KIND_CHOICE_CONTEXT, type CheckpointKind, type ConversationTurn, type KindChoiceContext, type KindChoiceGate, type KindChoiceKind, type KindChoiceOutcome } from './types'

const props = defineProps<{
  turn: ConversationTurn
  pending: boolean
  failed: boolean
  /** A: why the send failed (a failed message only). */
  failure?: SendFailure | null
  /** When the failed message is sent again by itself (ms since the epoch). */
  resendAt?: number
  /** sent while the AI answered; the AI answers it once the current answer ends. */
  waiting?: boolean
  readOnly?: boolean
  /** the ⋯ checkpoint menu is offered (context setting Use checkpoints). */
  canCheckpoint?: boolean
  /** This message's checkpoint kind when it is the chat's checkpoint, else null. */
  checkpointKind?: CheckpointKind | null
  checkpointBusy?: boolean
  myParticipantKey?: string | null
  /**
   * this message may draw the card kind choice row of its marker — the timeline's latest
   * AI answer with no person's message after it, nothing running, the row not closed yet (ConversationTimeline decides).
   */
  kindChoice?: boolean
  /** [Allow this time] cannot be pressed now: the chat's AI runs, a message is on its way or a press is being handled. */
  edgeAllowBlocked?: boolean
}>()

const emit = defineEmits<{
  mutate: [seq: number, body: string | null, done: (ok: boolean, error?: string) => void, version: number]
  retry: []
  checkpoint: [seq: number | null, kind?: CheckpointKind]
  /** the kind choice row is done (Keep as is, a switch made, or the card already had that kind); it is not drawn again. */
  'kind-choice-close': []
  /** [Allow this time] of this answer. */
  'edge-allow': [seq: number]
}>()

const { t, locale } = useI18n()

const editingVersion = ref(1)
const editing = ref(false)
const deleting = ref(false)
const editText = ref('')
const mutating = ref(false)
const mutationError = ref('')
/** A message with images or text files may have no text. */
const canSaveEdit = computed(() => editText.value.trim() !== '' || !!props.turn.images?.length || !!props.turn.texts?.length)
const canMutate = computed(() => !props.readOnly && !props.pending && !props.turn.deletedAt && props.turn.seq > 0 && props.turn.speaker === 'user' && !!props.myParticipantKey && props.turn.participantKey === props.myParticipantKey)
const editInput = ref<HTMLTextAreaElement | null>(null)
function startEdit(): void {
  editingVersion.value = props.turn.messageVersion ?? 1
  editText.value = props.turn.body
  mutationError.value = ''
  deleting.value = false
  editing.value = true
}
function startDelete(): void {
  editingVersion.value = props.turn.messageVersion ?? 1
  mutationError.value = ''
  editing.value = false
  deleting.value = true
}
function cancelMutation(): void {
  if (mutating.value) return
  editing.value = false
  deleting.value = false
  mutationError.value = ''
}
/** The box grows with its text; the CSS min (6 rows) and max (half the screen) bound it, past the max it scrolls. */
function fitEditInput(): void {
  const el = editInput.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = `${el.scrollHeight + el.offsetHeight - el.clientHeight}px`
}
/** Esc cancels (an edit or a deletion); Ctrl/⌘+Enter saves an edit. Never while an IME composes. */
function onEditKeydown(event: KeyboardEvent): void {
  if (event.isComposing) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    cancelMutation()
    return
  }
  if (editing.value && event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
    event.preventDefault()
    event.stopPropagation()
    if (canSaveEdit.value) saveMutation()
  }
}
// Opening the edit puts the caret at the end of the text, the box already sized to it.
watch(editing, async (on) => {
  if (!on) return
  await nextTick()
  const el = editInput.value
  if (!el) return
  fitEditInput()
  el.focus()
  el.setSelectionRange(el.value.length, el.value.length)
})
// Opening a deletion puts the focus on Cancel so Esc closes it and a stray Enter does not delete.
const editBox = ref<HTMLElement | null>(null)
/** A popup layer that keeps the Esc pressed in it or on its open trigger: a dialog, a modal, a menu, a list. */
const ESC_LAYER = '[role="dialog"], [aria-modal="true"], [role="menu"], [role="listbox"]'
/**
 * This message is on screen: still in the page, and neither it nor a parent is hidden (the Dock pane of a tab not shown
 * is `display: none` by v-show, so a chat behind the File tab keeps its deletion open but never takes an Esc).
 */
function shownOnScreen(element: Element | null): boolean {
  if (!element?.isConnected || element.closest('[hidden], [inert]')) return false
  for (let node: Element | null = element; node; node = node.parentElement) {
    if (getComputedStyle(node).display === 'none') return false
  }
  return true
}
/**
 * The focused element is the trigger of a popup that is open (another message's ⋯, the chat list, a model picker, ⚙):
 * that popup closes on this Esc. A button that only unfolds content in place (a command's details, a file preview) has
 * `aria-expanded` too but opens no popup, so it is not one.
 */
function opensPopup(element: Element): boolean {
  if (element.getAttribute('aria-expanded') !== 'true') return false
  const popup = element.getAttribute('aria-haspopup')
  if (popup && popup !== 'false') return true
  const controls = element.getAttribute('aria-controls')
  const controlled = controls ? document.getElementById(controls) : null
  if (controlled) return controlled.matches(ESC_LAYER)
  return !!element.parentElement?.querySelector(ESC_LAYER)
}
/** Another layer owns an Esc pressed on `element`: a dialog / menu / list the box is not in, or an open popup's trigger. */
function escOwnedElsewhere(element: Element): boolean {
  const layer = element.closest(ESC_LAYER)
  if (layer && !layer.contains(editBox.value)) return true
  return opensPopup(element)
}
/** An Esc this open deletion may take: not while an IME composes, not one already handled, never while not shown. */
function deletionEscape(event: KeyboardEvent): boolean {
  return deleting.value && event.key === 'Escape' && !event.isComposing && !event.defaultPrevented && shownOnScreen(rootEl.value)
}
function closeDeletionOn(event: KeyboardEvent): void {
  event.preventDefault()
  event.stopImmediatePropagation()
  cancelMutation()
}
/**
 * With the focus nowhere (BODY, right after the ⋯ menu closed) no element of the chat gets
 * the press, so the window takes it in the capture phase, before every document Esc (notifications, popovers, the mobile
 * back): only the deletion closes, and nothing is deleted. A press on a focused element is left to onDeleteEscapeInChat.
 */
function onDeleteEscapeUnfocused(event: KeyboardEvent): void {
  if (designerHidden() || !deletionEscape(event)) return
  const target = event.target
  if (target instanceof Element && target !== document.body && target !== document.documentElement) return
  closeDeletionOn(event)
}
/**
 * With the focus elsewhere in the chat (a command's details, the composer, another message's button) the press goes to the
 * focused element first: one that has its own Esc keeps it (another message's edit box cancels its edit, the title input
 * reverts — they stop the press or mark it handled). Otherwise it reaches the chat panel, where the deletion closes and
 * the press stops before the panel's window or the document see it. A press outside the chat (the File tool's search,
 * the canvas) belongs to that screen and never reaches here.
 */
function onDeleteEscapeInChat(event: KeyboardEvent): void {
  if (!deletionEscape(event)) return
  const target = event.target instanceof Element ? event.target : null
  if (!target || escOwnedElsewhere(target)) return
  closeDeletionOn(event)
}
/** The chat panel this message is in (a message shown alone: the message itself). */
let escapeScope: HTMLElement | null = null
function listenDeleteEscape(on: boolean): void {
  if (on) {
    window.addEventListener('keydown', onDeleteEscapeUnfocused, true)
    escapeScope = rootEl.value?.closest<HTMLElement>('.conv-panel') ?? rootEl.value
    escapeScope?.addEventListener('keydown', onDeleteEscapeInChat)
    return
  }
  window.removeEventListener('keydown', onDeleteEscapeUnfocused, true)
  escapeScope?.removeEventListener('keydown', onDeleteEscapeInChat)
  escapeScope = null
}
watch(deleting, async (on) => {
  listenDeleteEscape(false)
  if (!on) return
  listenDeleteEscape(true)
  await nextTick()
  editBox.value?.querySelector<HTMLElement>('[data-test="tl-mutate-cancel"]')?.focus()
})
onBeforeUnmount(() => listenDeleteEscape(false))
function saveMutation(): void {
  if (!canMutate.value || mutating.value) return
  mutating.value = true
  mutationError.value = ''
  emit('mutate', props.turn.seq, deleting.value ? null : editText.value, (ok, error) => {
    mutating.value = false
    if (ok) { editing.value = false; deleting.value = false }
    else mutationError.value = error || t('gui.conversation.message.change_failed')
  }, editingVersion.value)
}
watch(() => props.turn.deletedAt, () => { editing.value = false; deleting.value = false; editText.value = '' })
const isUser = computed(() => props.turn.speaker === 'user')
/** The typed text and the attached quick messages of a user message; null = show the body as written. */
const quickView = computed(() => (isUser.value ? parseQuickBody(props.turn.body) : null))
const failureText = computed(() => {
  const failure = props.failed ? props.failure : null
  if (!failure) return ''
  const reason = t(`gui.conversation.message.failure.${failure.reason}`)
  const summary = failure.status == null ? reason : `${reason} (HTTP ${failure.status})`
  return failure.detail ? `${summary}: ${failure.detail}` : summary
})
/** The send was cut off, not refused (a failed message restored after F5 has no reason any more). */
const interrupted = computed(() => props.failed && (!props.failure || isInterruptedSendFailure(props.failure)))
const now = ref(Date.now())
let countdown: ReturnType<typeof setInterval> | null = null
function stopCountdown(): void {
  if (countdown !== null) clearInterval(countdown)
  countdown = null
}
watch(() => props.resendAt, (at) => {
  stopCountdown()
  if (at === undefined) return
  now.value = Date.now()
  countdown = setInterval(() => { now.value = Date.now() }, 1000)
}, { immediate: true })
onBeforeUnmount(stopCountdown)
const notSentText = computed(() => {
  if (props.resendAt === undefined) return t('gui.conversation.message.not_sent')
  const left = Math.ceil((props.resendAt - now.value) / 1000)
  // Its time has come but the server is still unreachable: it goes once the connection is back.
  if (left <= 0 && connectionLost.value) return t('gui.conversation.header.reconnecting')
  return t('gui.conversation.message.resend_in', { n: Math.max(1, left) })
})
// FlowGate's own turn (the chat commit result) -- shown as Markdown like an AI message, but
// labelled FlowGate so it is never taken for the AI's reply.
const isSystem = computed(() => props.turn.speaker === 'system')
const edgeAllow = computed(() => (props.turn.speaker === 'ai' && !props.turn.deletedAt ? props.turn.edgeContext?.allow ?? null : null))
const edgeText = computed(() => (edgeAllow.value ? edgeAllowText(edgeAllow.value, t) : ''))
const rootEl = ref<HTMLElement | null>(null)

// the run result window's renderer (GFM tables, a copy button per code block), made once per
// message as in that window. The computed caches the parse: it runs again only when the body or the language (the
// code copy label) changes.
// an `fg-attachment:` link is drawn as a file chip instead of going through the safe link rule (which
// would leave only its text). The state of each file comes from the turn (`attachmentLinks`), read at each parse.
const chipLabels = (): AttachmentChipLabels => ({
  deleted: t('gui.conversation.message.file.deleted'),
  replaced: t('gui.conversation.message.file.replaced'),
  open: (name) => t('gui.conversation.message.file.open', { name }),
  download: (name) => t('gui.conversation.message.file.download', { name }),
})
const renderMarkdown = createMarkdownRenderer({
  copyLabel: () => t('gui.document_window.viewer.copy_code'),
  safe: true,
  link: (href, _inner, text) => {
    const key = attachmentKeyOf(href)
    return key ? attachmentChipHtml(attachmentChipOf(key, text, props.turn.attachmentLinks), chipLabels()) : null
  },
})
// the answer's `<!--fg-kind-choice …-->` line is never drawn (kindChoice.ts). In its place,
// at the end of the answer, the row 📄Requirement · 🐞Bug · Keep as is — only while the timeline allows it here (`kindChoice`) and
// the container's host says the card may switch now (the Inspector badge's rule). Its buttons carry `data-fg-action`
// like the file chips and are handled by the same delegated click (onBodyClick).
const kindMarker = computed(() => (isUser.value ? null : parseKindChoice(props.turn.body)))
const kindContext = inject<KindChoiceContext | null>(KIND_CHOICE_CONTEXT, null)
const kindGate = ref<KindChoiceGate | null>(null)
const kindBusy = ref(false)
let kindAsk = 0
const kindAllowed = computed(() => !!props.kindChoice && !props.readOnly && !props.pending && !props.failed && !props.turn.deletedAt)
const kindRowShown = computed(() => kindAllowed.value && !!kindMarker.value && kindGate.value?.shown === true)

/** Asks the host whether the row of `docId` may be drawn now; an older answer never lands on a newer question. */
async function readKindGate(docId: string | null): Promise<void> {
  const ask = ++kindAsk
  const host = docId ? kindContext?.host() ?? null : null
  if (!docId || !host) {
    kindGate.value = null
    return
  }
  let gate: KindChoiceGate
  try {
    gate = await host.gate(docId)
  } catch {
    gate = { shown: false, kind: null }
  }
  if (ask === kindAsk) kindGate.value = gate
}

// Asked each time the row becomes allowed here (e.g. when the AI run ends) and for another card; forgotten otherwise.
watch(
  () => (kindAllowed.value && kindMarker.value ? kindMarker.value.docId : null),
  (docId) => {
    if (!docId) {
      kindAsk += 1
      kindGate.value = null
      return
    }
    void readKindGate(docId)
  },
  { immediate: true },
)

const kindLabels = (): KindChoiceLabels => ({
  group: t('gui.conversation.message.kind_choice.group'),
  requirement: t('gui.conversation.message.kind_choice.requirement'),
  bug: t('gui.conversation.message.kind_choice.bug'),
  keep: t('gui.conversation.message.kind_choice.keep'),
  suggested: t('gui.conversation.message.kind_choice.suggested'),
})

const bodyHtml = computed(() => {
  if (isUser.value) return ''
  void locale.value
  return renderMarkdown(stripHiddenMarkers(stripKindChoice(props.turn.body)))
})
const html = computed(() => {
  if (isUser.value) return ''
  const marker = kindRowShown.value ? kindMarker.value : null
  if (!marker) return bodyHtml.value
  void locale.value
  return bodyHtml.value + kindChoiceRowHtml(marker, kindLabels(), kindBusy.value)
})

/**
 * A button of the row. Keep as is closes it. 📄Requirement / 🐞Bug switch the card's kind only (the body is never rewritten,
 * the AI is not called); a card that already has that kind is not switched, the row just closes. A refusal shows the
 * server's code in the panel's notice and asks the host again whether the row still applies.
 */
async function onKindChoice(action: KindChoiceAction): Promise<void> {
  const marker = kindMarker.value
  if (!marker || !kindRowShown.value || kindBusy.value) return
  if (action === KIND_CHOICE_ACTIONS.keep) {
    emit('kind-choice-close')
    return
  }
  const kind: KindChoiceKind = action === KIND_CHOICE_ACTIONS.R ? 'R' : 'B'
  if (kindGate.value?.kind === kind) {
    emit('kind-choice-close')
    return
  }
  const host = kindContext?.host() ?? null
  if (!host) return
  kindBusy.value = true
  let outcome: KindChoiceOutcome
  try {
    outcome = await host.change(marker.docId, kind)
  } catch {
    outcome = { ok: false, code: 'network' }
  } finally {
    kindBusy.value = false
  }
  if (outcome.ok) {
    emit('kind-choice-close')
    return
  }
  kindContext?.failed(outcome.code)
  await readKindGate(marker.docId)
}
/** A person's plain text with its file links as chips; null = no such link (the text is shown as written). */
const userHtml = computed(() => {
  if (!isUser.value || props.turn.deletedAt) return null
  void locale.value
  return plainTextWithChips(props.turn.body, props.turn.attachmentLinks, chipLabels())
})
const quickTextHtml = computed(() => {
  const text = quickView.value?.text
  if (!text) return null
  void locale.value
  return plainTextWithChips(text, props.turn.attachmentLinks, chipLabels())
})
const linkedFiles = computed(() => linkedFilesOf(props.turn.attachmentLinks))

const fileActions = useAttachmentLinkActions()
const fileError = ref('')
const downloadingKeys = new Set<string>()

/** A chip's button: ⬇ downloads the original at once, the name shows the file's row in the attachment window. */
async function onChipAction(button: Element): Promise<void> {
  const chip = button.closest<HTMLElement>('[data-file-key]')
  const key = chip?.dataset.fileKey
  if (!chip || !key) return
  fileError.value = ''
  if (button.getAttribute('data-fg-action') === 'download') {
    if (downloadingKeys.has(key)) return
    downloadingKeys.add(key)
    const done = await fileActions.download(key, chip.dataset.fileName ?? '')
    downloadingKeys.delete(key)
    if (!done) fileError.value = t('gui.conversation.message.file.download_failed')
    return
  }
  if (!(await fileActions.focus(key))) fileError.value = t('gui.conversation.message.file.not_found')
}

type CopyState = 'idle' | 'done' | 'failed'
const COPY_FLASH_MS = 1500
const CODE_COPY_ICON = '⧉'

const copyState = ref<CopyState>('idle')
const copyLabel = computed(() =>
  copyState.value === 'done'
    ? t('gui.conversation.message.copied')
    : copyState.value === 'failed'
      ? t('gui.conversation.message.copy_failed')
      : t('gui.conversation.message.copy'),
)

let copyTimer: ReturnType<typeof setTimeout> | null = null
let copyAttempt = 0
const codeTimers = new Map<Element, ReturnType<typeof setTimeout>>()
const codeAttempts = new WeakMap<Element, number>()
// Bumped when the shown text changes (another turn, a new body, a new language) and when the message leaves: a copy
// still in flight then reports nowhere, so an earlier result never lands on the new state.
let generation = 0

function resetCodeButton(button: Element): void {
  button.textContent = CODE_COPY_ICON
  button.classList.remove('code-copy-btn--copied', 'code-copy-btn--failed')
}

function resetCopyFeedback(): void {
  generation += 1
  if (copyTimer !== null) clearTimeout(copyTimer)
  copyTimer = null
  copyState.value = 'idle'
  for (const [button, timer] of codeTimers) {
    clearTimeout(timer)
    resetCodeButton(button)
  }
  codeTimers.clear()
}

watch([() => props.turn.seq, () => props.turn.body, html], resetCopyFeedback)
onBeforeUnmount(resetCopyFeedback)

/** The whole message as written (Markdown source with its tables and code fences), never the rendered HTML. */
async function copyBody(): Promise<void> {
  const gen = generation
  const attempt = ++copyAttempt
  const copied = await copyToClipboard(props.turn.body, rootEl.value)
  // Only the latest click on the same text reports.
  if (gen !== generation || attempt !== copyAttempt) return
  copyState.value = copied ? 'done' : 'failed'
  if (copyTimer !== null) clearTimeout(copyTimer)
  copyTimer = setTimeout(() => {
    copyTimer = null
    copyState.value = 'idle'
  }, COPY_FLASH_MS)
}

/** A code block's copy button (the renderer's wrapper): only the code of the block that was pressed. */
async function onBodyClick(event: MouseEvent): Promise<void> {
  const chipButton = (event.target as Element | null)?.closest?.('[data-fg-action]')
  if (chipButton) {
    event.stopPropagation()
    event.preventDefault()
    const action = chipButton.getAttribute('data-fg-action')
    if (isKindChoiceAction(action)) await onKindChoice(action)
    else await onChipAction(chipButton)
    return
  }
  const button = (event.target as Element | null)?.closest?.('.code-copy-btn')
  if (!button) return
  event.stopPropagation()
  const code = button.closest('.code-block-wrapper')?.querySelector('code')
  if (!code) return
  const gen = generation
  const attempt = (codeAttempts.get(button) ?? 0) + 1
  codeAttempts.set(button, attempt)
  const copied = await copyToClipboard(code.textContent ?? '', rootEl.value)
  if (gen !== generation || codeAttempts.get(button) !== attempt || !button.isConnected) return
  const previous = codeTimers.get(button)
  if (previous !== undefined) clearTimeout(previous)
  resetCodeButton(button)
  button.textContent = copied ? '✓' : '✕'
  button.classList.add(copied ? 'code-copy-btn--copied' : 'code-copy-btn--failed')
  codeTimers.set(
    button,
    setTimeout(() => {
      codeTimers.delete(button)
      resetCodeButton(button)
    }, COPY_FLASH_MS),
  )
}
</script>

<style scoped src="./timelineMessage.css"></style>

<style>
/* no hover on touch, so the code copy button is always shown. 18px header, 44px ::after touch areas. */
html[data-device]:not([data-device='desktop']) .tl-md .code-copy-btn {
  opacity: 1;
}

html[data-device]:not([data-device='desktop']) .tl-copy,
html[data-device]:not([data-device='desktop']) .tl-more .tlm-btn,
html[data-device]:not([data-device='desktop']) .tl-retry {
  position: relative;
}

html[data-device]:not([data-device='desktop']) .tl-copy::after,
html[data-device]:not([data-device='desktop']) .tl-more .tlm-btn::after {
  content: '';
  position: absolute;
  inset: -13px -14px -15px; /* 1px border: 44×44, reaching 4px above the bubble */
}

html[data-device]:not([data-device='desktop']) .tl-retry::after {
  content: '';
  position: absolute;
  right: -6px;
  bottom: -13px; /* 4px below the bubble */
  left: -6px;
  height: 44px;
}

/* ⧉ and ⋯ are 26px apart so their 44px areas do not overlap. */
html[data-device]:not([data-device='desktop']) .tl-copy + .tl-more,
html[data-device]:not([data-device='desktop']) .tl-copy + .tl-sr + .tl-more {
  margin-left: 21px;
}
</style>
