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
    <div class="tl-bubble">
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
        <!-- flowgate.v02test.0067 #2: a read chat's answer written while a card of the Flow ran (it may have read files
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
        <!-- flowgate.v02test.0025: the ⋯ menu ("체크포인트 사용" only, a stored message only): send from this message /
             from the next message / clear. -->
        <TimelineMessageMenu
          v-if="(canCheckpoint || canMutate) && turn.seq > 0 && !pending"
          class="tl-more"
          :seq="turn.seq"
          :kind="checkpointKind ?? null"
          :busy="checkpointBusy || mutating"
          :can-checkpoint="canCheckpoint"
          :can-mutate="canMutate"
          @edit="editingVersion = turn.messageVersion ?? 1; editText = turn.body; editing = true; deleting = false"
          @remove="editingVersion = turn.messageVersion ?? 1; deleting = true; editing = false"
          @checkpoint="(seq, kind) => (seq == null ? emit('checkpoint', null) : emit('checkpoint', seq, kind))"
        />
      </div>
      <!-- A person's own input stays plain text; an AI's message is Markdown (tables, code blocks with copy) rendered by
           the shared renderer in safe mode: raw HTML is shown as text, unsafe links and every image as text only. -->
      <div v-if="turn.deletedAt" class="tl-text" data-test="tl-deleted">{{ t('gui.conversation.message.deleted') }}</div>
      <div v-else-if="editing || deleting" class="tl-text">
        <textarea v-if="editing" v-model="editText" class="tl-edit-input" data-test="tl-edit-input" :disabled="mutating" />
        <span v-else>{{ t('gui.conversation.message.delete_confirm') }}</span>
        <button type="button" :disabled="mutating || (editing && !editText.trim())" data-test="tl-mutate-save" @click="saveMutation">{{ t('gui.conversation.save') }}</button>
        <button type="button" :disabled="mutating" @click="editing = false; deleting = false">{{ t('gui.conversation.cancel') }}</button>
      </div>
      <!-- flowgate.v02test.0072 card 4: a message sent with quick messages shows only the typed text, and under it the
           quick message titles in row order in their kind colour (red 계속 / blue 1회); hovering a title shows its text.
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
      <!-- v02test.0074 (시안 v2 · 6): `[name](fg-attachment:<key>)` is drawn as a file chip (icon · name · size · ⬇) in a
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
      <TimelineImages v-if="!turn.deletedAt && turn.images?.length" :images="turn.images" />
      <p v-if="failed" class="tl-note tl-note--failed">
        {{ t('gui.conversation.message.failed') }}
        <!-- A: the failure's short reason (class of the HTTP status, and the status). -->
        <span v-if="failureText" class="tl-failure" data-test="tl-failure" :data-reason="failure?.reason">{{ failureText }}</span>
        <button v-if="!readOnly" type="button" class="tl-retry" data-test="tl-retry" @click="emit('retry')">{{ t('gui.conversation.retry') }}</button>
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { copyToClipboard } from '../../core/interaction/clipboard'
import { createMarkdownRenderer } from '../../core/markdown/markdownRenderer'
import TimelineAudio from './TimelineAudio.vue'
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
import { parseQuickBody } from './quickMessages/quickMarkup'
import { formatTimelineTime } from './timeline'
import type { SendFailure } from './timeline'
import type { CheckpointKind, ConversationTurn } from './types'

const props = defineProps<{
  turn: ConversationTurn
  pending: boolean
  failed: boolean
  /** A: why the send failed (a failed message only). */
  failure?: SendFailure | null
  /** sent while the AI answered; the AI answers it once the current answer ends. */
  waiting?: boolean
  readOnly?: boolean
  /** flowgate.v02test.0025: the ⋯ checkpoint menu is offered (context setting 체크포인트 사용). */
  canCheckpoint?: boolean
  /** This message's checkpoint kind when it is the chat's checkpoint, else null. */
  checkpointKind?: CheckpointKind | null
  checkpointBusy?: boolean
  myParticipantKey?: string | null
}>()

const emit = defineEmits<{ mutate: [seq: number, body: string | null, done: (ok: boolean, error?: string) => void, version: number]; retry: []; checkpoint: [seq: number | null, kind?: CheckpointKind] }>()

const { t, locale } = useI18n()

const editingVersion = ref(1)
const editing = ref(false)
const deleting = ref(false)
const editText = ref('')
const mutating = ref(false)
const mutationError = ref('')
const canMutate = computed(() => !props.readOnly && !props.pending && !props.turn.deletedAt && props.turn.seq > 0 && props.turn.speaker === 'user' && !!props.myParticipantKey && props.turn.participantKey === props.myParticipantKey)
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
// FlowGate's own turn (the chat commit result) -- shown as Markdown like an AI message, but
// labelled FlowGate so it is never taken for the AI's reply.
const isSystem = computed(() => props.turn.speaker === 'system')
const rootEl = ref<HTMLElement | null>(null)

// the run result window's renderer (GFM tables, a copy button per code block), made once per
// message as in that window. The computed caches the parse: it runs again only when the body or the language (the
// code copy label) changes.
// v02test.0074: an `fg-attachment:` link is drawn as a file chip instead of going through the safe link rule (which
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
const html = computed(() => {
  if (isUser.value) return ''
  void locale.value
  return renderMarkdown(props.turn.body)
})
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
    await onChipAction(chipButton)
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

<style scoped>
.tl-edit-input { width: 100%; min-height: 5em; box-sizing: border-box; font: inherit; }
/* card 4 (시안 v7): small titles only — no background, border or icon; the colour tells the kind. */
.tl-quick-titles {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 8px;
  margin-top: 2px;
  font-size: 10.5px;
  line-height: 1.4;
}
.tl-quick-title {
  cursor: default;
  white-space: nowrap;
}
.tl-quick-title.is-sticky {
  color: var(--fg2-status-danger-fg);
}
.tl-quick-title.is-once {
  color: var(--fg2-status-info-fg);
}
.tl-seen-during-run {
  flex: 0 0 auto;
  padding: 0 5px;
  border: 1px solid var(--fg2-status-warning-border);
  border-radius: 8px;
  background: var(--fg2-status-warning-bg);
  color: var(--fg2-status-warning-fg);
  font-size: 10px;
  line-height: 15px;
  font-weight: 600;
  white-space: nowrap;
}
.tl-waiting {
  flex: 0 0 auto;
  padding: 0 5px;
  border-radius: 8px;
  background: var(--fg2-status-info-bg);
  color: var(--fg2-status-info-fg);
  font-size: 10px;
  line-height: 15px;
  font-weight: 600;
}

.tl-msg {
  display: flex;
  width: 100%;
}

.tl-msg--user {
  justify-content: flex-end;
}

.tl-bubble {
  max-width: 92%;
  min-width: 0;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-control-surface);
  padding: 7px 8px 8px;
  color: var(--fg2-control-fg);
}

.tl-msg--user .tl-bubble {
  border-color: var(--fg2-status-info-border);
  background: var(--fg2-status-info-bg);
  color: var(--fg2-text);
}

.tl-msg.is-pending .tl-bubble {
  opacity: 0.7;
}

.tl-msg.is-failed .tl-bubble {
  border-color: var(--fg2-status-danger-border);
}

/* One line that never widens the bubble: the model badge gives way first (ellipsis); the rest keep their size. */
.tl-meta {
  min-width: 0;
  min-height: 18px;
  display: flex;
  align-items: center;
  gap: 5px;
  margin-bottom: 3px;
  color: var(--fg2-muted);
  font-size: 10px;
  white-space: nowrap;
}

.tl-speaker {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 4px;
  font-weight: 700;
  color: var(--fg2-text);
}

.tl-avatar {
  width: 15px;
  height: 15px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: var(--fg2-control-surface-strong);
  color: var(--fg2-status-info-fg);
  font-size: 8px;
}

.tl-msg--ai .tl-avatar {
  color: var(--fg2-violet);
}

.tl-msg--system .tl-bubble {
  border-style: dashed;
  background: transparent;
}

.tl-msg--system .tl-avatar {
  color: var(--fg2-muted);
}

/* B: no fixed cap -- the name is shown in full and the bubble widens to fit it (up to its own
   max-width, 92% of the panel), so a short reply such as "ok" still shows the whole name. Only when the line has no
   more room (narrow panel, zoom) does the slot shrink (flex-shrink 1, min-width 0) and the badge end in an ellipsis;
   the speaker / time / copy / menu never shrink. The title keeps the full name. */
.tl-provider-slot {
  flex: 0 1 auto;
  min-width: 0;
  display: flex;
  overflow: hidden;
}

.tl-provider {
  min-width: 0;
  flex: 0 1 auto;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 1px 5px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius-pill);
  color: var(--fg2-muted);
}

.tl-time {
  flex-shrink: 0;
  margin-left: auto;
  color: var(--fg2-muted-2);
}

.tl-copy {
  flex-shrink: 0;
  margin-left: auto;
  width: 18px;
  height: 18px;
  padding: 0;
  display: grid;
  place-items: center;
  border: 1px solid transparent;
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: var(--fg2-muted);
  font: inherit;
  font-size: 11px;
  line-height: 1;
  cursor: pointer;
}

/* The time already takes the free space; the copy button then sits right after it. */
.tl-time + .tl-copy {
  margin-left: 0;
}

.tl-copy:hover,
.tl-copy:focus-visible {
  border-color: var(--fg2-line-strong);
  color: var(--fg2-text);
}

.tl-copy.is-done {
  color: var(--fg2-status-success-fg);
}

.tl-copy.is-failed {
  color: var(--fg2-status-danger-fg);
}

.tl-more {
  margin-left: auto;
}

.tl-time + .tl-more,
.tl-copy + .tl-more,
.tl-sr + .tl-more {
  margin-left: 0;
}

.tl-sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}

.tl-text {
  font-size: 12px;
  line-height: 1.48;
  white-space: pre-wrap;
  word-break: break-word;
}

/* the rendered AI message. HTML carries its own line breaks, so pre-wrap is not kept here (the
   user's plain text keeps it). Wide tables and long code lines scroll inside the bubble and never widen the panel. */
.tl-md {
  min-width: 0;
  white-space: normal;
  word-break: normal;
  overflow-wrap: break-word;
}

.tl-md :deep(> :first-child) {
  margin-top: 0;
}

.tl-md :deep(> :last-child) {
  margin-bottom: 0;
}

.tl-md :deep(p) {
  margin: 0 0 0.6em;
}

.tl-md :deep(h1),
.tl-md :deep(h2),
.tl-md :deep(h3),
.tl-md :deep(h4),
.tl-md :deep(h5),
.tl-md :deep(h6) {
  margin: 0.8em 0 0.4em;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--fg2-text);
}

.tl-md :deep(ul),
.tl-md :deep(ol) {
  margin: 0 0 0.6em;
  padding-left: 1.4em;
}

.tl-md :deep(ul) {
  list-style: disc;
}

.tl-md :deep(ol) {
  list-style: decimal;
}

.tl-md :deep(li > ul),
.tl-md :deep(li > ol) {
  margin-bottom: 0;
}

.tl-md :deep(blockquote) {
  margin: 0 0 0.6em;
  padding-left: 8px;
  border-left: 2px solid var(--fg2-line-strong);
  color: var(--fg2-muted);
}

.tl-md :deep(a) {
  color: var(--fg2-blue);
}

.tl-md :deep(hr) {
  border: 0;
  border-top: 1px solid var(--fg2-line);
  margin: 0.8em 0;
}

.tl-md :deep(code) {
  font-family: 'JetBrains Mono', monospace;
  font-size: 11px;
}

.tl-md :deep(:not(pre) > code) {
  padding: 0 3px;
  border-radius: 3px;
  background: var(--fg2-control-surface-strong);
  overflow-wrap: anywhere;
}

.tl-md :deep(table) {
  display: block;
  max-width: 100%;
  overflow-x: auto;
  border-collapse: collapse;
  margin: 0 0 0.6em;
  font-size: 11.5px;
}

.tl-md :deep(th),
.tl-md :deep(td) {
  border: 1px solid var(--fg2-line-strong);
  padding: 3px 6px;
  text-align: left;
  vertical-align: top;
}

.tl-md :deep(th) {
  background: var(--fg2-control-surface-flat);
  color: var(--fg2-text);
  font-weight: 600;
}

.tl-md :deep(.code-block-wrapper) {
  position: relative;
  margin: 0 0 0.6em;
}

.tl-md :deep(pre) {
  margin: 0;
  padding: 7px 30px 7px 9px;
  overflow-x: auto;
  white-space: pre;
  word-break: normal;
  overflow-wrap: normal;
  background: var(--fg2-bg);
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius);
  line-height: 1.45;
}

.tl-md :deep(.code-copy-btn) {
  position: absolute;
  top: 4px;
  right: 4px;
  padding: 1px 6px;
  font-size: 11px;
  color: var(--fg2-muted);
  background: var(--fg2-panel);
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius-sm);
  cursor: pointer;
  opacity: 0;
  transition: opacity 0.15s, color 0.15s;
}

/* Shown on hover and on keyboard focus (not hover-only), and while it reports a result. */
.tl-md :deep(.code-block-wrapper:hover .code-copy-btn),
.tl-md :deep(.code-copy-btn:focus-visible) {
  opacity: 1;
}

.tl-md :deep(.code-copy-btn--copied) {
  color: var(--fg2-status-success-fg);
  border-color: var(--fg2-status-success-border);
  opacity: 1;
}

.tl-md :deep(.code-copy-btn--failed) {
  color: var(--fg2-status-danger-fg);
  border-color: var(--fg2-status-danger-border);
  opacity: 1;
}

/* v02test.0074: a linked file as a chip inside the text (the chip is renderer / attachmentLinks.ts HTML, hence :deep).
   Theme variables only. One line, never wider than the bubble: the name gives way with an ellipsis. */
.tl-text :deep(.tl-fchip) {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 100%;
  margin: 0 1px;
  padding: 0 3px 0 5px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-control-surface-flat);
  color: var(--fg2-text);
  font-size: 11.5px;
  line-height: 1.5;
  vertical-align: bottom;
  white-space: nowrap;
}

.tl-text :deep(.tl-fchip-ico) {
  flex: 0 0 auto;
  font-size: 11px;
}

.tl-text :deep(.tl-fchip-name) {
  flex: 0 1 auto;
  min-width: 0;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tl-text :deep(button.tl-fchip-name) {
  cursor: pointer;
}

.tl-text :deep(button.tl-fchip-name:hover),
.tl-text :deep(button.tl-fchip-name:focus-visible) {
  color: var(--fg2-blue);
  text-decoration: underline;
}

.tl-text :deep(.tl-fchip-size),
.tl-text :deep(.tl-fchip-tag) {
  flex: 0 0 auto;
  color: var(--fg2-muted);
  font-size: 10.5px;
}

.tl-text :deep(.tl-fchip--replaced .tl-fchip-tag) {
  color: var(--fg2-status-warning-fg);
}

.tl-text :deep(.tl-fchip-dl) {
  flex: 0 0 auto;
  width: 18px;
  height: 16px;
  padding: 0;
  display: grid;
  place-items: center;
  border: 0;
  border-left: 1px solid var(--fg2-line-strong);
  background: transparent;
  color: var(--fg2-status-info-fg);
  font: inherit;
  font-size: 10.5px;
  line-height: 1;
  cursor: pointer;
}

.tl-text :deep(.tl-fchip-dl:hover),
.tl-text :deep(.tl-fchip-dl:focus-visible) {
  color: var(--fg2-text);
  background: var(--fg2-control-surface-strong);
}

/* A deleted file: grey, struck through, no button. */
.tl-text :deep(.tl-fchip--deleted) {
  border-style: dashed;
  background: transparent;
  color: var(--fg2-muted);
}

.tl-text :deep(.tl-fchip--deleted .tl-fchip-name) {
  font-weight: 400;
  text-decoration: line-through;
}

.tl-note {
  margin: 5px 0 0;
  font-size: 10px;
  color: var(--fg2-status-warning-fg);
}

.tl-note--failed {
  color: var(--fg2-status-danger-fg);
}

.tl-failure {
  margin-left: 4px;
}

.tl-retry {
  margin-left: 6px;
  border: 0;
  background: transparent;
  color: var(--fg2-status-info-fg);
  font: inherit;
  text-decoration: underline;
  cursor: pointer;
}
</style>

<style>
/* F91: no hover on touch, so the code copy button is always shown. F91-13: 18px header, 44px ::after touch areas. */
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
