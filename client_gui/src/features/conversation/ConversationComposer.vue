<!-- @third-party Lucide: https://github.com/lucide-icons/lucide; ISC (including upstream inherited notices). Full text: third_party/licenses/lucide-LICENSE.txt at repository root. -->
<template>
  <!-- bottom of the Conversation. Every control drives an existing
       contract through the session; nothing here opens a dialog — settings, the
       menus and the manual-copy fallback are inline. the earlier change (v9): input and send on
       the first line; AI picker, source mode icons, settings (⚙) and the ⋯ menu (mention copy,
       AI call) on the second. `sourceLocked` turns the source mode icons off with the
       reason (the Flow's Graph run); nothing else changes. -->
  <form
    class="conv-compose"
    :class="{ 'is-dragging': dragging }"
    data-test="conv-composer"
    @submit.prevent="submit"
    @dragover="onDragOver"
    @dragleave="onDragLeave"
    @drop="onDrop"
  >
    <div v-if="manualCopyText" class="conv-manual" data-test="conv-manual-copy">
      <div class="conv-manual-head">
        <span>{{ t('gui.conversation.composer.manual_copy_title') }}</span>
        <button type="button" class="conv-link" data-test="conv-manual-copy-again" @click="emit('manual-copy-again')">
          {{ t('gui.conversation.composer.manual_copy_again') }}
        </button>
        <button type="button" class="conv-link" @click="emit('manual-copy-dismiss')">{{ t('gui.conversation.close') }}</button>
      </div>
      <textarea class="conv-manual-text" readonly spellcheck="false" :value="manualCopyText" @focus="($event.target as HTMLTextAreaElement).select()"></textarea>
    </div>

    <!-- pasted / dropped images and long pasted texts wait here (upload state, ✕) until the message is sent. -->
    <ComposerImageStrip
      :images="attach.images.value"
      :notice="imagesRefused ? 'ai_unsupported' : attach.notice.value"
      @remove="removeImage"
      @retry="attach.retry"
      @dismiss-notice="dismissImageNotice"
      :texts="files.texts.value"
      :text-notice="files.refused.value"
      :read-text="files.read"
      @remove-text="(id) => files.remove(id, unsentTextIds)"
      @retry-text="files.retry"
      @expand-text="expandText"
      @dismiss-text-notice="files.refused.value = false"
    />

    <!-- Voice input: live partial text, "transcribing…" with Cancel, and the last voice notice. -->
    <ComposerVoiceNotice :voice="voice" />

    <!-- quick message buttons right above the input (the signed-in account's own list, the same in every project);
         ＋ Add / ✎ Edit / right-click edit are the row's own and always offered once the list is shown. -->
    <ComposerQuickMessages
      :items="quick.items.value"
      :visible="quick.visible.value && (!compact || toolsOpen)"
      :is-on="quick.isOn"
      :disabled="!!readOnly"
      :can-edit="quick.canEdit.value"
      :editing="quick.editing.value"
      :save="(input, id) => (id === null ? quick.create(input) : quick.update(id, input))"
      :remove="quick.remove"
      :move="quick.move"
      @toggle="quick.toggle"
      @update:editing="quick.setEditing"
    />

    <div class="conv-pill" :class="{ 'has-side-stop': sendWhileRunning && stopMode !== null, 'is-compact': compact }">
      <!-- a phone held sideways keeps one input line; the quick messages and the row below fold into this ⋯. -->
      <button
        v-if="compact"
        type="button"
        class="conv-more"
        data-test="conv-more"
        :aria-expanded="toolsOpen"
        :title="t('gui.conversation.composer.more_tools')"
        :aria-label="t('gui.conversation.composer.more_tools')"
        @click="toolsOpen = !toolsOpen"
      >
        <span aria-hidden="true">⋯</span>
      </button>
      <textarea
        ref="inputEl"
        v-model="draft"
        class="conv-input"
        data-test="conv-input"
        rows="1"
        :placeholder="t('gui.conversation.composer.placeholder')"
        :aria-label="t('gui.conversation.composer.placeholder')"
        :disabled="disabled || readOnly || sending"
        @input="onInput"
        @paste="onPaste"
        @keydown="onQuickKey"
        @keydown.enter.exact.prevent="submit"
      ></textarea>
      <!-- Voice input: recording pill and mic (always rendered so the row keeps its grid columns). -->
      <ComposerVoiceBar :voice="voice" :disabled="voiceDisabled" />
      <!-- while the AI answers and something is typed, the message can be sent (its AI call
           follows the answer); the stop stays next to it. -->
      <button
        v-if="sendWhileRunning && stopMode !== null"
        type="button"
        class="conv-send is-stop conv-stop-side"
        :class="{ 'is-stopping': stopMode === 'requested' }"
        data-test="conv-stop"
        :title="stopTitle"
        :aria-label="stopTitle"
        :disabled="stopMode === 'requested'"
        @click="emit('stop')"
      >
        <span aria-hidden="true">{{ stopMode === 'requested' ? '…' : '■' }}</span>
      </button>
      <!-- while a chat AI run is in flight the send button is a STOP button. the earlier change B: with
           `stopState` it is one from the press of send on (chat created, message stored, AI call starting). -->
      <button
        :type="isStop ? 'button' : 'submit'"
        class="conv-send"
        :class="{ 'is-stop': isStop, 'is-stopping': stopMode === 'requested' }"
        data-test="conv-send"
        :title="sendTitle"
        :aria-label="sendTitle"
        :disabled="isStop ? stopMode === 'requested' : disabled || readOnly || sending || aiPending || (draft.trim() === '' && !hasQuick && !hasImages && !hasTexts) || attach.blocked.value || files.blocked.value"
        @click="onSendButton"
      >
        <!-- T: a stop under way is a muted spinning ring instead of ■ (… with reduced motion), so a
             pressed stop button no longer looks like the one that can still be pressed. -->
        <span v-if="stopMode === 'requested'" class="conv-send-stopping" data-test="conv-send-stopping" aria-hidden="true">
          <span class="conv-send-ring"></span>
          <span class="conv-send-dots">…</span>
        </span>
        <span v-else aria-hidden="true">{{ isStop ? '■' : sending ? '…' : '➤' }}</span>
      </button>
    </div>

    <!-- a failed send says so on its own bubble (with its retry); the composer no longer repeats it. -->
    <!-- while the chat's AI is still being read, send waits without any line under the input
         (the passing "checking" line was removed); if it could not be read, say why and offer a
         retry: nothing is sent on an AI the user did not see chosen. -->
    <div v-if="aiPickStatus === 'error'" class="conv-ai-pick is-error" role="alert" data-test="conv-ai-pick-error">
      <span>{{ aiPickError ? `${t('gui.conversation.composer.ai_pick_failed')} (${aiPickError})` : t('gui.conversation.composer.ai_pick_failed') }}</span>
      <button type="button" class="conv-link" data-test="conv-ai-pick-retry" @click="emit('retry-ai-pick')">
        {{ t('gui.conversation.composer.ai_pick_retry') }}
      </button>
    </div>
    <div v-if="submission?.phase === 'failed' && submission.stage !== 'send'" role="status" aria-live="polite" data-test="conv-submission">
      {{ t(`gui.conversation.composer.failed_${submission.stage}`, { attempt: submission.attempt }) }}
    </div>

    <div v-show="!compact || toolsOpen" class="conv-assist">
      <ComposerModelPicker
        :providers="providers"
        :selected-id="selectedProviderId"
        :default-id="defaultProviderId"
        :status="providersStatus"
        :disabled="readOnly"
        @select="(id) => emit('select-provider', id)"
      />
      <ComposerSourceModes
        :modes="settings.sourceAccessModes"
        :current="settings.sourceAccessMode"
        :pending="pendingSourceMode"
        :disabled="readOnly"
        :locked="sourceLocked"
        @set="(mode) => emit('set-source-mode', mode)"
      />
      <!-- Attachments: opens / closes this Flow's attachment window (the container does it). v02test.0074 0011-T (mockup
           21wdt1cz case 2): a bordered square button drawn like the source mode group next to it (same height, border,
           corner, surface, hover / focus / pressed rules), the Lucide paperclip line icon at the mode icons' size and
           stroke, blue while the window is open, and the AI's waiting upload requests as a yellow dot on its top-right
           corner (absolute, so the button never grows; none at 0, 99+ above 99). -->
      <button
        type="button"
        class="conv-attach"
        :class="{ 'is-open': attachmentsOpen }"
        data-test="conv-attachments"
        :aria-pressed="attachmentsOpen"
        :title="attachLabel"
        :aria-label="attachLabel"
        @click="emit('toggle-attachments')"
      >
        <LineIcon name="paperclip" class="conv-attach-icon" />
        <span v-if="attachmentsPending > 0" class="conv-attach-badge" aria-hidden="true" data-test="conv-attachments-badge">{{ attachBadge }}</span>
      </button>
      <span class="conv-assist-spacer"></span>
      <ComposerSettings
        ref="settingsEl"
        :timeout-enabled="chatId !== null"
        :settings="settings"
        :saving="savingSettings"
        :has-providers="hasProviders"
        :disabled="readOnly"
        :providers="providers"
        @save="(patch, done) => emit('save-settings', patch, done)"
      />
      <ComposerToolsMenu
        :has-providers="hasProviders"
        :running="running"
        :mention-disabled="disabled || chatId === null || copyingMention"
        :invoke-disabled="disabled || chatId === null || readOnly || running"
        :settings-disabled="readOnly"
        @copy-mention="emit('copy-mention')"
        @invoke-ai="emit('invoke-ai')"
        @open-settings="settingsEl?.openSettings?.()"
      />
    </div>
  </form>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch, type DeepReadonly } from 'vue'
import { useI18n } from 'vue-i18n'
import LineIcon from '../../components/ui/LineIcon.vue'
import { useDevice } from '../../core/device'
import ComposerImageStrip from './ComposerImageStrip.vue'
import ComposerModelPicker from './ComposerModelPicker.vue'
import ComposerQuickMessages from './ComposerQuickMessages.vue'
import ComposerSettings from './ComposerSettings.vue'
import ComposerSourceModes from './ComposerSourceModes.vue'
import ComposerToolsMenu from './ComposerToolsMenu.vue'
import ComposerVoiceBar from './ComposerVoiceBar.vue'
import ComposerVoiceNotice from './ComposerVoiceNotice.vue'
import { createComposerImages, isImageFile } from './composerImages'
import { createComposerTexts } from './composerTexts'
import { draftKey, draftStamp, draftUserId, loadDraft, saveDraft, type DraftOwner, type DraftSendSnapshot } from './drafts'
import { bodyBytes, inputText, isLongText, MAX_BODY_BYTES, storedBody, textIds } from './messageTexts'
import { typedTextOf } from './quickMessages/quickMarkup'
import { buildOutgoingText, useQuickMessages } from './quickMessages/useQuickMessages'
import type { ResentMessage } from './sessionContract'
import { createSubmissionTrace, type SubmissionTrace, type SubmissionPhase } from './submissionTrace'
import type { PendingTurn } from './timeline'
import type { ChatProvider, ChatSettings, ChatSettingsPatch, ConversationTurn, SourceAccessMode } from './types'
import { deleteMessageAudio, type TurnAudio } from './voice/api'
import { installVoiceMessages } from './voice/messages'
import { useVoiceInput } from './voice/useVoiceInput'
import { loadVoice } from './voice/voiceStore'

const props = withDefaults(defineProps<{
  /** The open chat; null while a new chat is a draft (its first send creates it). */
  chatId: string | null
  /** The Flow's attachment window is open (the attachments button shows pressed). */
  attachmentsOpen?: boolean
  /** AI upload requests of this chat still waiting for a decision (the attachments button badge; none shown at 0). */
  attachmentsPending?: number
  projectId?: string | null
  groupId?: string | null
  draftIntentId?: string | null
  /** Nothing can be sent now (no Flow, the chat is loading). */
  disabled: boolean
  readOnly?: boolean
  settings: DeepReadonly<ChatSettings>
  savingSettings: boolean
  pendingSourceMode: SourceAccessMode | null
  /** the Flow's Graph run locks the source access mode. */
  sourceLocked?: boolean
  providers: readonly ChatProvider[]
  selectedProviderId: string
  /** my default AI; the AI picker lists it first. Absent = none. */
  defaultProviderId?: string | null
  providersStatus: string
  /**
   * whether the open chat's AI is settled ('loading' / 'error': send waits). Absent = 'ready'.
   */
  aiPickStatus?: 'ready' | 'loading' | 'error'
  /** why the chat's AI could not be read (with 'error'). */
  aiPickError?: string | null
  hasProviders: boolean
  sending: boolean
  submission?: SubmissionPhase | null
  running: boolean
  runStarting: boolean
  /** ids of the images carried by the chat's messages not stored yet: taken out of the input, they stay on the server. */
  unsentImageIds?: readonly string[]
  /** The same for the text files they carry. */
  unsentTextIds?: readonly string[]
  /** The messages of a chat (or of a new chat not made yet) not stored yet, also of one that is not open. */
  unsentOf?: (owner: DraftOwner) => readonly PendingTurn[]
  /** The chat's stored messages: what they carry cannot be sent again. */
  turns?: readonly DeepReadonly<ConversationTurn>[]
  cancelling: boolean
  /**
   * B: the stop button's state from the press of send on ('available' = can be pressed,
   * 'requested' = a stop is under way). Absent: the stop button follows `running` / `runStarting` / `cancelling`.
   */
  stopState?: 'none' | 'available' | 'requested'
  copyingMention: boolean
  manualCopyText: string | null
  /** Sends one message; resolves true when the server accepted it (the draft clears then). */
  onSend: (text: string, snapshot?: DraftSendSnapshot, trace?: SubmissionTrace) => Promise<boolean>
}>(), { attachmentsOpen: false, attachmentsPending: 0 })

const emit = defineEmits<{
  'toggle-attachments': []
  'select-provider': [providerId: string]
  'retry-ai-pick': []
  'save-settings': [patch: ChatSettingsPatch, done: (ok: boolean) => void]
  'set-source-mode': [mode: SourceAccessMode]
  'copy-mention': []
  'invoke-ai': []
  stop: []
  'manual-copy-again': []
  'manual-copy-dismiss': []
}>()

const { t } = useI18n()
installVoiceMessages(useI18n({ useScope: 'global' }))
/** The corner badge: the waiting count, capped so a large number never widens the dot. */
const attachBadge = computed(() => (props.attachmentsPending > 99 ? '99+' : String(props.attachmentsPending)))
const attachLabel = computed(() =>
  props.attachmentsPending > 0
    ? t('gui.conversation.composer.attachments_pending', { n: props.attachmentsPending })
    : t('gui.conversation.composer.attachments'),
)

const inputEl = ref<HTMLTextAreaElement | null>(null)
const settingsEl = ref<InstanceType<typeof ComposerSettings> | null>(null)
function currentOwner(): DraftOwner | null {
  if (!props.chatId && (!props.projectId || !props.groupId || !props.draftIntentId)) return null
  return { userId: draftUserId(), projectId: props.projectId ?? '', groupId: props.groupId ?? '',
    intentId: props.draftIntentId ?? '', chatId: props.chatId }
}

let visibleOwner = currentOwner()
// the attached images follow the same owner as the text (chat or new-chat draft).
const ownerRef = shallowRef<DraftOwner | null>(visibleOwner)
const attach = createComposerImages(() => ownerRef.value)
attach.restore(visibleOwner)
// and so do the long pasted texts.
const files = createComposerTexts(() => ownerRef.value)
files.restore(visibleOwner)
// The stamp of the stored draft this window last read or wrote, per draft key: any other stamp is another window's draft.
const stamps = new Map<string, string | null>()
function readDraft(owner: DraftOwner | null): string {
  if (owner) stamps.set(draftKey(owner), draftStamp(owner))
  return loadDraft(owner)
}
function writeDraft(owner: DraftOwner, text: string, moved?: string | null): void {
  stamps.set(draftKey(owner), saveDraft(owner, text, moved))
}
const stampOf = (owner: DraftOwner) => stamps.get(draftKey(owner)) ?? null
const draft = ref(readDraft(visibleOwner))
const revisions = new Map<string, number>()
// `draftBody` = what the input held at the press (the snapshot body also carries the quick messages sent with it);
// `stamps` = the stamp of the stored draft that goes with the send, per draft key.
const pending = new Set<{ snapshot: DraftSendSnapshot; owners: DraftOwner[]; draftBody?: string; stamps?: Map<string, string | null> }>()
const sameScope = (a: DraftOwner, b: DraftOwner) => a.userId === b.userId && a.projectId === b.projectId && a.groupId === b.groupId && a.intentId === b.intentId

watch(
  () => [props.projectId, props.groupId, props.draftIntentId, props.chatId, draftUserId()] as const,
  () => {
    const owner = currentOwner()
    // Only this send's explicitly bound null -> CH transition may carry its input.
    const transfer = owner && [...pending].find(({ snapshot }) => snapshot.owner.chatId === null &&
      snapshot.createdChatId === owner.chatId && sameScope(snapshot.owner, owner) &&
      visibleOwner && draftKey(visibleOwner) === draftKey(snapshot.owner))
    if (transfer && owner && visibleOwner && !loadDraft(owner)) {
      revisions.set(draftKey(owner), revisions.get(draftKey(visibleOwner)) ?? 0)
      // Still the same draft: a message sent from it finds it in the chat by its stamp.
      writeDraft(owner, draft.value, stampOf(visibleOwner))
      // The input moves to the chat: it does not stay in the new-chat draft too. Another window's text there does.
      if (draftStamp(visibleOwner) === stampOf(visibleOwner)) writeDraft(visibleOwner, '')
      attach.transfer(visibleOwner, owner)
      files.transfer(visibleOwner, owner)
      transfer.owners.push(owner)
      transfer.stamps?.set(draftKey(owner), stampOf(owner))
    } else {
      draft.value = readDraft(owner)
    }
    // The once quick messages of a message still on its way or failed stay with its chat: off in the next one, on again
    // back here. A new chat just made for this send is the same place.
    if (!transfer) {
      quick.park(unsentQuick(visibleOwner))
      quick.unpark(unsentQuick(owner))
    }
    visibleOwner = owner
    ownerRef.value = owner
    attach.restore(owner)
    files.restore(owner)
    void nextTick(autoGrow)
  },
)

// ── quick messages — the row above the input and the text a send carries ──────────────
// The list belongs to the account, so a project switch neither reloads it nor turns its buttons off.
const quick = useQuickMessages({ userId: draftUserId })
watch(() => draftUserId(), () => { void quick.load() }, { immediate: true })
const unsentQuick = (owner: DraftOwner | null) =>
  (owner ? props.unsentOf?.(owner) ?? [] : []).flatMap((item) => item.quickPresses ? [item.quickPresses] : [])
/** An on quick message lets an empty input be sent (the quick messages alone go out). */
const hasQuick = computed(() => quick.active.value.length > 0)
/** So does a ready image (the image alone goes out). */
const hasImages = computed(() => attach.readyIds.value.length > 0)
/** And a text file. */
const hasTexts = computed(() => files.ready.value.length > 0)

/** Alt+1..9 in the input turns the row's 1st..9th button on / off. */
function onQuickKey(event: KeyboardEvent): void {
  if (!event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.isComposing) return
  const digit = /^Digit([1-9])$/.exec(event.code ?? '')?.[1] ?? /^[1-9]$/.exec(event.key ?? '')?.[0]
  if (!digit || props.readOnly) return
  if (quick.toggleAt(Number(digit) - 1)) event.preventDefault()
}

// null = no stop button (the send button shows).
const stopMode = computed<'available' | 'requested' | null>(() => {
  if (props.stopState !== undefined) return props.stopState === 'none' ? null : props.stopState
  if (!props.running) return null
  return props.cancelling || props.runStarting ? 'requested' : 'available'
})
const aiPending = computed(() => props.aiPickStatus !== undefined && props.aiPickStatus !== 'ready')
// an AI answering does not hold a typed message, an image or a text file: the button sends it, the stop moves beside it.
const sendWhileRunning = computed(() => props.running && !props.sending && (draft.value.trim() !== '' || hasImages.value || hasTexts.value))
const isStop = computed(() => stopMode.value !== null && !sendWhileRunning.value)

const stopTitle = computed(() =>
  props.cancelling || stopMode.value === 'requested' ? t('gui.conversation.composer.stopping') : t('gui.conversation.composer.stop'))

const sendTitle = computed(() => {
  if (isStop.value && (props.cancelling || (props.stopState !== undefined && stopMode.value === 'requested'))) return t('gui.conversation.composer.stopping')
  if (isStop.value) return t('gui.conversation.composer.stop')
  return t('gui.conversation.composer.send')
})

function autoGrow(): void {
  const el = inputEl.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = `${Math.min(el.scrollHeight, 110)}px`
}

function onInput(): void {
  const owner = visibleOwner
  if (owner) {
    const key = draftKey(owner)
    revisions.set(key, (revisions.get(key) ?? 0) + 1)
    writeDraft(owner, draft.value)
  }
  autoGrow()
}

// ── message images — paste, drop, state of the attached ones ──────────────────────
const canAttach = computed(() => !props.disabled && !props.readOnly && !props.sending)
const dragging = ref(false)

function clipboardImages(data: DataTransfer | null): File[] {
  if (!data) return []
  const files = Array.from(data.files ?? []).filter(isImageFile)
  if (files.length) return files
  return Array.from(data.items ?? []).flatMap((item) => {
    const file = item.kind === 'file' && item.type.startsWith('image/') ? item.getAsFile() : null
    return file ? [file] : []
  })
}

function onPaste(event: ClipboardEvent): void {
  if (!canAttach.value) return
  // Text that comes with an image (a copied spreadsheet range, a web selection) is pasted as text, as before.
  const text = event.clipboardData?.getData('text/plain')
  if (text) {
    // A long one becomes a file (a chip); any other goes into the input.
    if (!isLongText(text)) return
    event.preventDefault()
    files.add(text)
    return
  }
  const images = clipboardImages(event.clipboardData)
  if (!images.length) return
  event.preventDefault()
  attach.add(images)
}

/** Opens a chip back into the input, on a new line after what is typed. A message over its limit is not made. */
async function expandText(localId: string): Promise<void> {
  const owner = visibleOwner
  const text = await files.read(localId).catch(() => null)
  if (text === null || !canAttach.value || visibleOwner !== owner || !files.texts.value.some((entry) => entry.localId === localId)) return
  const joined = (draft.value && draft.value.replace(/\n?$/, '\n')) + inputText(text)
  if (bodyBytes(joined) > MAX_BODY_BYTES) {
    files.refused.value = true
    return
  }
  files.remove(localId, props.unsentTextIds)
  draft.value = joined
  onInput()
  void nextTick(() => {
    autoGrow()
    inputEl.value?.focus()
  })
}

const carriesFiles = (event: DragEvent) => Array.from(event.dataTransfer?.types ?? []).includes('Files')

// A file dragged over the input never goes to the browser — also while sending or when the input is
// locked (the browser would open the image and leave the app). Then nothing is taken (dropEffect none). Drags
// without `Files` (text, quick message order) keep their default.
function onDragOver(event: DragEvent): void {
  if (!carriesFiles(event)) return
  event.preventDefault()
  if (!canAttach.value) {
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'none'
    return
  }
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy'
  dragging.value = true
}

function onDragLeave(event: DragEvent): void {
  const next = event.relatedTarget as Node | null
  if (!next || !(event.currentTarget as HTMLElement | null)?.contains(next)) dragging.value = false
}

function onDrop(event: DragEvent): void {
  dragging.value = false
  if (!carriesFiles(event)) return
  event.preventDefault()
  if (!canAttach.value) return
  attach.add(Array.from(event.dataTransfer?.files ?? []))
}

onBeforeUnmount(() => {
  attach.dispose()
  files.dispose()
})

// Images alone are not sent to an AI that cannot take them: it would get an empty message. The picked AI is the one
// that answers the message, also while another answer is being written.
const aiRefusesImages = computed(() => props.providers.find((p) => p.id === props.selectedProviderId)?.acceptsImages === false)
const imagesRefused = ref(false)
watch([() => props.selectedProviderId, draft, hasQuick, hasTexts, () => attach.images.value.length, ownerRef], () => { imagesRefused.value = false })

function dismissImageNotice(): void {
  imagesRefused.value = false
  attach.dismissNotice()
}

/** An image a failed message still carries stays on the server, so that message can be sent again. */
function removeImage(localId: string): void {
  attach.remove(localId, props.unsentImageIds)
}

// ── Voice input: the mic records; the text goes into the input, or the recording is sent as a voice message ─────
const voiceDisabled = computed(() => props.disabled || !!props.readOnly || props.sending)
const voice = useVoiceInput({
  owner: currentOwner,
  onText: insertText,
  onAudio: sendAudio,
})
onMounted(() => { void loadVoice() })

/** Appends transcribed text to the input (a space apart from what is typed) and keeps it as the draft. */
function insertText(text: string): void {
  const current = draft.value
  const separator = current && !/\s$/.test(current) ? ' ' : ''
  draft.value = `${current}${separator}${text}`
  onInput()
  void nextTick(() => {
    autoGrow()
    const el = inputEl.value
    if (!el) return
    el.focus()
    el.setSelectionRange?.(draft.value.length, draft.value.length)
  })
}

/**
 * Sends an uploaded recording as its own message (body = the server's transcript, plus the audio id). What is typed
 * in the input stays there. When the message cannot go out now, the transcript is put into the input instead and the
 * unsent upload is removed, so nothing said is lost.
 */
async function sendAudio(audio: TurnAudio, owner: DraftOwner): Promise<boolean> {
  const current = currentOwner()
  if (!current || !sameScope(owner, current) || owner.chatId !== current.chatId) {
    void deleteMessageAudio(owner.groupId, audio.audioId).catch(() => undefined)
    return false
  }
  const body = audio.text.trim()
  const blocked = !owner || !body || props.disabled || props.readOnly || props.sending || aiPending.value ||
    [...pending].some((p) => draftKey(p.snapshot.owner) === draftKey(owner))
  if (blocked) {
    const flowId = owner.groupId
    if (flowId) void deleteMessageAudio(flowId, audio.audioId).catch(() => undefined)
    if (body) insertText(body)
    return false
  }
  const snapshot: DraftSendSnapshot = { owner: { ...owner }, body, revision: -1, audio: audio.audioId }
  const send = { snapshot, owners: [snapshot.owner] }
  pending.add(send)
  try {
    return await props.onSend(body, snapshot, createSubmissionTrace())
  } finally {
    pending.delete(send)
  }
}

/**
 * A stop that ends at once turns this button back into the submit button before the browser is done with the same
 * click, which would then send what is left in the composer: a click used as a stop never submits.
 */
function onSendButton(event: MouseEvent): void {
  if (!isStop.value) return
  event.preventDefault()
  emit('stop')
}

async function submit(): Promise<void> {
  const trace = createSubmissionTrace()
  trace.mark('submit')
  const text = draft.value.trim()
  const owner = visibleOwner
  // the on quick messages (row order) go after the typed text; a hidden row (load failed) adds nothing.
  const quickSent = quick.active.value
  const imageIds = [...attach.readyIds.value]
  const textFiles = files.ready.value
  if (!owner || (!text && !quickSent.length && !imageIds.length && !textFiles.length) || props.disabled || props.readOnly || props.sending || aiPending.value) return
  // An image still uploading, failed or gone holds the send: it would otherwise be left out without a word.
  if (attach.blocked.value || files.blocked.value) return
  if ([...pending].some((p) => draftKey(p.snapshot.owner) === draftKey(owner))) return
  if (!text && !quickSent.length && !textFiles.length && aiRefusesImages.value) {
    imagesRefused.value = true
    return
  }
  const draftBody = draft.value
  const outgoing = quickSent.length ? buildOutgoingText(text, quickSent) : text
  // With quick messages the snapshot body is the text that went out, so a retried bubble still matches this send.
  const snapshot: DraftSendSnapshot = { owner: { ...owner }, body: quickSent.length ? outgoing : draftBody,
    revision: revisions.get(draftKey(owner)) ?? 0, ...(imageIds.length ? { images: imageIds } : {}),
    ...(textFiles.length ? { texts: textFiles } : {}), ...(quickSent.length ? { quickIds: quickSent.map((item) => item.id), quickPresses: quick.take(quickSent) } : {}) }
  // Persist before the first await, even if this owner is hidden by the time it fails. A draft another window
  // stored since stays: it is that window's unsent text.
  if (!loadDraft(owner) || draftStamp(owner) === stampOf(owner)) writeDraft(owner, draftBody)
  if (text) snapshot.draftStamp = stampOf(owner)
  const send = { snapshot, owners: [snapshot.owner], draftBody, stamps: new Map([[draftKey(owner), stampOf(owner)]]) }
  pending.add(send)
  let ok = false
  try {
    ok = await props.onSend(outgoing, snapshot, trace)
  } finally {
    pending.delete(send)
  }
  if (!ok) return
  // accepted: the once (Once) buttons that went with it turn off; a failed send keeps them on, and so does a new press.
  quick.consume(quickSent, snapshot.quickPresses)
  // The server linked the images to the message: they leave the composer (they are not deleted).
  attach.sent(imageIds)
  files.sent(textIds(textFiles))
  for (const target of send.owners) {
    const key = draftKey(target)
    if ((revisions.get(key) ?? 0) !== snapshot.revision) continue
    // Every window of the chat writes this one stored draft: another window's stays in it, the same words included.
    if (loadDraft(target) === draftBody && draftStamp(target) === (send.stamps.get(key) ?? null)) writeDraft(target, '')
    if (!visibleOwner || draftKey(visibleOwner) !== key || draft.value !== draftBody) continue
    draft.value = ''
    await nextTick()
    if (visibleOwner && draftKey(visibleOwner) === key) {
      autoGrow()
      inputEl.value?.focus()
    }
  }
}

// A message stored without this input's send (its failed bubble tried again, resent by itself, or stored although its
// answer was lost) takes its images and files out of the input, and its text too while the input still holds just that.
watch(() => [props.turns, attach.images.value, files.texts.value] as const, () => {
  const shown = visibleOwner
  const key = shown && draftKey(shown)
  if ([...pending].some((send) => send.owners.some((owner) => draftKey(owner) === key))) return
  for (const turn of props.turns ?? []) {
    const taken = [attach.sent((turn.images ?? []).map((image) => image.imageId)), files.sent(textIds(turn.texts))]
    const active = quick.active.value
    if (!taken.includes(true) || storedBody(active.length ? buildOutgoingText(draft.value.trim(), active) : draft.value) !== turn.body) continue
    draft.value = ''
    quick.consume(active.filter((item) => !quick.isBorrowed(item.id)))
    // A draft another window stored since stays: it is that window's unsent text.
    if (shown && draftStamp(shown) === stampOf(shown)) onInput()
    void nextTick(autoGrow)
  }
})

// one input line on a phone held sideways; the rest opens with ⋯ and closes again when the phone turns back.
const device = useDevice()
const compact = computed(() => device.kind.value === 'phone-landscape')
const toolsOpen = ref(false)
watch(compact, () => { toolsOpen.value = false })

/** A first message has its chat: it leaves the new-chat draft this window holds, also when that is on screen. */
function draftSent({ owner, body, images, texts }: DraftSendSnapshot): void {
  // Of that draft only: the chat made shows them until its message is stored.
  attach.sent(images ?? [], [owner])
  files.sent(textIds(texts), [owner])
  if (!visibleOwner || draftKey(visibleOwner) !== draftKey(owner) || loadDraft(owner) || draft.value.trim() !== typedTextOf(body)) return
  draft.value = ''
  void nextTick(autoGrow)
}

/**
 * A message of this chat was stored without this input's submit. The input is emptied while it still holds the draft
 * that message was sent from, and the once quick messages sent with it turn off; the focus stays where it is.
 * The buttons are the same ones in every chat: with another chat on screen they turn off too, or they would go with
 * its next message. One turned on again since the send stays on, and so does one that is part of a text edited since.
 */
function resent({ owner, stamp, snapshot, quickPresses }: ResentMessage): boolean {
  const key = draftKey(owner)
  const shown = !!visibleOwner && draftKey(visibleOwner) === key
  // Quick messages alone leave no draft to know the input by: it is unchanged while still empty at that revision.
  const same = shown && (stamp !== null ? stampOf(owner) === stamp
    : !!snapshot?.quickIds?.length && !draft.value && (revisions.get(key) ?? 0) === snapshot.revision)
  if (quickPresses && (same || !shown || !draft.value)) quick.consume(quick.items.value, quickPresses)
  if (!same) return false
  draft.value = ''
  stamps.set(key, null)
  void nextTick(autoGrow)
  return true
}

/** [+] on the blank new chat already on screen: shows what another window stored in it since. */
function reread(): void {
  if (!visibleOwner || draft.value) return
  draft.value = readDraft(visibleOwner)
  attach.restore(visibleOwner)
  files.restore(visibleOwner)
  void nextTick(autoGrow)
}

defineExpose({ focus: () => inputEl.value?.focus(), draftStampOf: stampOf, draftSent, resent, reread })
</script>

<style scoped src="./conversationComposer.css"></style>

<style>
/* phones and tablets (`data-device` other than desktop). 16px text so iOS does not zoom into the input; the PC
   keeps the rules above. Unscoped so the composer's own child controls are reached. */
/* 44px input line; PC-like buttons with 44px touch areas (::before where the button already has an ::after). */
html[data-device]:not([data-device='desktop']) .conv-input {
  height: 44px;
  min-height: 44px;
  margin-right: 4px;
  padding: 12px 10px 10px;
  font-size: 16px;
}

/* Mic and send: 36×36, the same 4px margins, 8px apart, 4px from the input and the right edge, bottoms on one line. */
html[data-device]:not([data-device='desktop']) .conv-pill {
  grid-template-columns: minmax(0, 1fr) auto auto;
  padding-right: 4px;
}

html[data-device]:not([data-device='desktop']) .conv-pill.has-side-stop {
  grid-template-columns: minmax(0, 1fr) auto auto auto;
}

html[data-device]:not([data-device='desktop']) .conv-pill.is-compact {
  grid-template-columns: 44px minmax(0, 1fr) auto auto;
}

html[data-device]:not([data-device='desktop']) .conv-pill.is-compact.has-side-stop {
  grid-template-columns: 44px minmax(0, 1fr) auto auto auto;
}

html[data-device]:not([data-device='desktop']) .conv-pill.is-compact .conv-input {
  max-height: 44px;
}

html[data-device]:not([data-device='desktop']) .conv-send,
html[data-device]:not([data-device='desktop']) .conv-pill .cvb-mic {
  position: relative;
  width: 36px;
  height: 36px;
  margin: 4px 0;
}

html[data-device]:not([data-device='desktop']) .conv-pill .cvb-mic,
html[data-device]:not([data-device='desktop']) .conv-pill .conv-stop-side {
  margin-right: 8px;
}

html[data-device]:not([data-device='desktop']) .conv-send::after,
html[data-device]:not([data-device='desktop']) .conv-pill .cvb-mic::after {
  content: '';
  position: absolute;
  inset: -5px; /* from the padding box: 1px border + 4px = 44×44 */
}

/* The row below the input: 32px buttons, 12px apart, so the 44px areas meet without overlapping. */
html[data-device]:not([data-device='desktop']) .conv-assist {
  height: auto;
  min-height: 32px;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 6px;
}

/* The source mode group: 44px wide cells in a 32px frame; the areas grow up and down only (the cells touch). */
html[data-device]:not([data-device='desktop']) .conv-assist .csm {
  height: 32px;
  overflow: visible;
}

html[data-device]:not([data-device='desktop']) .conv-assist .csm button {
  width: 44px;
  height: 30px;
}

html[data-device]:not([data-device='desktop']) .conv-assist .csm button:first-child {
  border-radius: calc(var(--fg2-control-radius-sm) - 1px) 0 0 calc(var(--fg2-control-radius-sm) - 1px);
}

html[data-device]:not([data-device='desktop']) .conv-assist .csm button:last-child {
  border-radius: 0 calc(var(--fg2-control-radius-sm) - 1px) calc(var(--fg2-control-radius-sm) - 1px) 0;
}

html[data-device]:not([data-device='desktop']) .conv-assist .csm button::before {
  content: '';
  position: absolute;
  inset: -7px -1px -7px 0; /* over the 1px divider to the next cell */
}

html[data-device]:not([data-device='desktop']) .conv-assist .csm button:last-child::before {
  inset: -7px 0;
}

html[data-device]:not([data-device='desktop']) .conv-assist .conv-attach,
html[data-device]:not([data-device='desktop']) .conv-assist .csx-btn,
html[data-device]:not([data-device='desktop']) .conv-assist .ctm-btn {
  position: relative;
  width: 32px;
  height: 32px;
}

html[data-device]:not([data-device='desktop']) .conv-assist .cmp-model-btn {
  position: relative;
  height: 32px;
}

html[data-device]:not([data-device='desktop']) .conv-assist .conv-attach::before,
html[data-device]:not([data-device='desktop']) .conv-assist .csx-btn::before,
html[data-device]:not([data-device='desktop']) .conv-assist .ctm-btn::before,
html[data-device]:not([data-device='desktop']) .conv-assist .cmp-model-btn::before {
  content: '';
  position: absolute;
  inset: -7px; /* 1px border + 6px */
}

/* the AI picker's icon button (composer below 420px); 32×32 like the other icon buttons. */
@container (max-width: 419.98px) {
  html[data-device]:not([data-device='desktop']) .conv-assist .cmp-model-btn {
    width: 32px;
  }
}

/* Menu and list rows: content height; the whole row is the target. */
html[data-device]:not([data-device='desktop']) .conv-compose .cmp-model-opt,
html[data-device]:not([data-device='desktop']) .conv-compose .ctm-item {
  min-height: 36px;
}

/* Quick messages: 32px chips; 6px strip padding (offset by a -6px margin) keeps the scroll box from cutting the areas. */
html[data-device]:not([data-device='desktop']) .conv-compose .conv-quick-scroll {
  padding-block: 6px;
  margin-block: -6px;
}

html[data-device]:not([data-device='desktop']) .conv-compose .conv-quick button {
  position: relative;
  min-height: 32px;
}

html[data-device]:not([data-device='desktop']) .conv-compose .conv-quick-btn,
html[data-device]:not([data-device='desktop']) .conv-compose .conv-quick-act {
  min-width: 44px;
}

html[data-device]:not([data-device='desktop']) .conv-compose .conv-quick-del {
  min-width: 32px;
}

html[data-device]:not([data-device='desktop']) .conv-compose .conv-quick button::after {
  content: '';
  position: absolute;
  inset: -7px -1px; /* 1px border + 6px */
}

html[data-device]:not([data-device='desktop']) .conv-compose .conv-quick .conv-quick-del::after {
  inset: -6px 0;
}
</style>

