<template>
  <!-- a non-message entry of the timeline: a work change (§6) or a status event (§3). It is recorded where it
       happened and scrolls up with the messages after it; nothing here is pinned above the composer.
       The run change card lists its files, each opening the stored diff. -->
  <div v-if="activity.kind === 'change'" class="tl-act tl-act--change" data-test="tl-change">
    <!-- with more than 5 files the whole header is the fold button
         (keyboard, aria-expanded / aria-controls); up to 5 files it stays the plain header it always was. -->
    <component
      :is="foldable ? 'button' : 'div'"
      class="tl-act-head"
      :class="{ 'tl-change-fold': foldable }"
      :type="foldable ? 'button' : undefined"
      :aria-expanded="foldable ? changeOpen : undefined"
      :aria-controls="foldable ? changeFilesId : undefined"
      :title="foldable ? (changeOpen ? t('gui.conversation.change.fold') : t('gui.conversation.change.unfold')) : undefined"
      :data-test="foldable ? 'tl-change-fold' : undefined"
      @click="foldable ? toggleChange() : undefined"
    >
      <span v-if="foldable" class="tl-fold-caret" :class="{ 'is-open': changeOpen }" aria-hidden="true">▸</span>
      <span aria-hidden="true">±</span>
      <span>{{ t('gui.conversation.change.title') }}</span>
      <span class="tl-act-state" data-test="tl-change-count">{{ t('gui.conversation.change.files', { n: summary.fileCount }) }}</span>
    </component>
    <div class="tl-act-body">
      <div class="tl-change-stats">
        <span class="tl-stat" data-test="tl-change-added">+{{ summary.added ?? '—' }}</span>
        <span class="tl-stat tl-stat--del" data-test="tl-change-removed">−{{ summary.removed ?? '—' }}</span>
        <span v-if="summary.firstName" class="tl-change-name">
          {{ summary.fileCount > 1 ? t('gui.conversation.change.and_more', { name: summary.firstName, n: summary.fileCount - 1 }) : summary.firstName }}
        </span>
      </div>
      <!-- 0126: an unfolded long list must show that it scrolls — its own visible scrollbar, a half-cut last row,
           a fade while rows remain below and a 「N more」 line under it (the app-wide thin dark scrollbar hid it). -->
      <div
        v-if="!foldable || changeOpen"
        class="tl-change-scroll"
        :class="{ 'is-more': foldable && changeMore > 0 }"
        :style="foldable ? { '--tl-change-sb': `${changeScrollbar}px` } : undefined"
        data-test="tl-change-scroll"
      >
        <ul
          ref="changeListEl"
          :id="foldable ? changeFilesId : undefined"
          class="tl-change-files"
          :class="{ 'tl-change-files--scroll': foldable }"
          data-test="tl-change-files"
          @scroll="measureChangeList"
        >
          <li v-for="file in activity.files" :key="file.path">
            <button
              type="button"
              class="tl-change-file"
              data-test="tl-change-file"
              :data-path="file.path"
              aria-haspopup="dialog"
              :title="t('gui.conversation.change.open_file', { path: file.path })"
              @click="emit('open-file', activity.runId, file.path)"
            >
              <span class="tl-file-status" :data-status="file.status ?? ''">{{ file.status ?? '?' }}</span>
              <span class="tl-file-path">{{ file.path }}</span>
              <span v-if="file.insertions == null && file.deletions == null" class="tl-file-nums">{{ t('gui.conversation.change.no_stats') }}</span>
              <span v-else class="tl-file-nums">+{{ file.insertions ?? 0 }} −{{ file.deletions ?? 0 }}</span>
            </button>
          </li>
        </ul>
      </div>
      <div v-if="foldable && changeOpen && changeMore > 0" class="tl-change-more" data-test="tl-change-more">
        <span aria-hidden="true">↓</span> {{ t('gui.conversation.change.more_below', { n: changeMore }) }}
      </div>
      <div class="tl-act-actions">
        <button type="button" class="tl-act-btn" data-test="tl-change-open" @click="emit('open-change')">
          {{ t('gui.conversation.change.open') }}
        </button>
      </div>
    </div>
  </div>

  <div v-else class="tl-status-group">
  <!-- one root for the line and its last-message box; `display: contents` keeps both laid out as before. -->
  <div
    ref="rootEl"
    class="tl-status"
    :class="[`tl-status--${activity.tone}`, { 'tl-status--running': running, 'tl-status--flow-wait': activity.code === 'follow_up_flow_waiting' }]"
    data-test="tl-status"
    :data-code="activity.code ?? undefined"
    role="status"
  >
    <!-- the run in progress looks like the question policy conversation's "AI가 답하는 중…". -->
    <span v-if="running" class="tl-dots" data-test="tl-running-dots" aria-hidden="true"><i /><i /><i /></span>
    <!-- messages wait for the answer after the current one. -->
    <span v-if="activity.code === 'follow_up_waiting'" data-test="tl-follow-up" aria-hidden="true">⏳</span>
    <!-- an edit / edit-once / execute call waits for the card's run of the Flow. -->
    <span v-if="activity.code === 'follow_up_flow_waiting'" data-test="tl-flow-wait" aria-hidden="true">⏳</span>
    <span class="tl-status-text">{{ statusText }}</span>
    <!-- [중지] gives up the wait only; the card's run goes on. -->
    <button
      v-if="activity.code === 'follow_up_flow_waiting' && !readOnly"
      type="button"
      class="tl-act-btn tl-act-btn--cancel-wait"
      data-test="tl-flow-wait-cancel"
      :title="t('gui.conversation.status.follow_up_flow_cancel_title')"
      @click="emit('cancel-wait')"
    >{{ t('gui.conversation.status.follow_up_flow_cancel') }}</button>
    <!-- drop the running answer now and answer again with the waiting messages. -->
    <template v-if="activity.code === 'follow_up_waiting' && replyNow">
      <button
        type="button"
        class="tl-act-btn tl-act-btn--reply-now"
        data-test="tl-reply-now"
        :disabled="replyNow.stopping || readOnly"
        :title="replyNow.editsFiles ? t('gui.conversation.status.follow_up_reply_now_edit_warning') : undefined"
        :aria-describedby="replyNow.editsFiles ? replyNowWarnId : undefined"
        @click="emit('reply-now')"
      >{{ replyNow.stopping ? t('gui.conversation.status.follow_up_reply_now_stopping') : t('gui.conversation.status.follow_up_reply_now') }}</button>
      <span v-if="replyNow.editsFiles" :id="replyNowWarnId" class="tl-sr" data-test="tl-reply-now-warning">{{ t('gui.conversation.status.follow_up_reply_now_edit_warning') }}</span>
    </template>
    <span v-if="activity.createdAt" class="tl-status-time" :title="activity.createdAt">{{ formatTimelineTime(activity.createdAt) }}</span>
    <!-- C: a warning / error line copies its whole text (the wording and the server detail). -->
    <button
      v-if="copyText"
      type="button"
      class="tl-copy"
      :class="copyState === 'idle' ? null : `is-${copyState}`"
      data-test="tl-status-copy"
      :data-state="copyState"
      :aria-label="copyLabel"
      :title="copyLabel"
      @click="copy"
    >{{ copyIcon }}</button>
    <span v-if="copyState !== 'idle'" class="tl-sr" role="status">{{ copyLabel }}</span>
  </div>
  <!-- a remote CLI run that ended without a reply turn left its last message on the run record only.
       Its content lines (marks removed, secrets and local paths masked) run on as one paragraph clamped to
       3 screen lines; "… n more lines" counts the original lines the clamp does not show whole (measured). The
       whole text opens in the AI notification detail window (modeless, one at a time), never in place. -->
  <div
    v-if="dying"
    class="tl-dying"
    data-test="tl-dying"
    role="group"
    :aria-label="t('gui.conversation.status.dying_title')"
  >
    <div class="tl-dying-head">{{ t('gui.conversation.status.dying_title') }}</div>
    <p ref="dyingTextEl" class="tl-dying-text" data-test="tl-dying-text"><template v-for="(line, i) in dying.lines" :key="i"><span class="tl-dying-line" data-test="tl-dying-line">{{ line }}</span>{{ i < dying.lines.length - 1 ? ' ' : '' }}</template></p>
    <div class="tl-dying-foot">
      <span v-if="dyingMore > 0" class="tl-dying-more" data-test="tl-dying-more">{{ t('gui.conversation.status.dying_more', { n: dyingMore }) }}</span>
      <button type="button" class="tl-act-btn tl-dying-open" data-test="tl-dying-open" @click="openDying">{{ t('gui.conversation.status.dying_open') }}</button>
    </div>
  </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { formatTimelineTime, summarizeChange } from './timeline'
import { isChangeFoldable, isChangeOpen, toggleChangeOpen } from './changeFold'
import { dyingMessagePreview, hiddenDyingLines } from './dyingMessage'
import { openAiNotificationDetail } from '@/features/notifications/aiNotificationDetailWindow'
import type { TimelineActivityEntry } from './types'
import { useCopyFeedback } from './useCopyFeedback'

const props = defineProps<{
  activity: TimelineActivityEntry
  readOnly?: boolean
  /**
   * the [Stop now and answer again] of the follow-up line (code `follow_up_waiting`). Given only
   * while a message waits; `stopping`: it was pressed and the stop is under way; `editsFiles`: the running call may
   * edit files, so the button warns that a stop can leave an edit half done.
   */
  replyNow?: { stopping: boolean; editsFiles: boolean }
}>()

const emit = defineEmits<{
  'reply-now': []
  'cancel-wait': []
  'open-change': []
  'open-file': [runId: string, path: string]
}>()

const { t, te } = useI18n()

const summary = computed(() =>
  summarizeChange(props.activity.kind === 'change' ? props.activity : { files: [], filesChanged: 0, insertions: null, deletions: null }),
)

// the fold state of a change card lives outside this component (per run id).
const foldable = computed(() => props.activity.kind === 'change' && isChangeFoldable(props.activity.files.length))
const changeOpen = computed(() => props.activity.kind === 'change' && isChangeOpen(props.activity.runId))
const changeFilesId = computed(() => `tl-change-files-${props.activity.kind === 'change' ? props.activity.runId : props.activity.id}`)
function toggleChange(): void {
  if (props.activity.kind === 'change') toggleChangeOpen(props.activity.runId)
}

// 0126: how many rows of an unfolded long list are still below its visible part (0 once scrolled to the end), and the
// width of its scrollbar so the fade over the list stops short of it.
const changeListEl = ref<HTMLElement | null>(null)
const changeMore = ref(0)
const changeScrollbar = ref(0)
function measureChangeList(): void {
  const el = changeListEl.value
  if (!el || !foldable.value) {
    changeMore.value = 0
    return
  }
  changeScrollbar.value = Math.max(0, el.offsetWidth - el.clientWidth)
  if (el.scrollHeight - el.scrollTop - el.clientHeight <= 1) {
    changeMore.value = 0
    return
  }
  const bottom = el.getBoundingClientRect().bottom
  changeMore.value = Array.from(el.children).filter((row) => row.getBoundingClientRect().bottom > bottom + 1).length
}

let changeResize: ResizeObserver | null = null
watch(changeListEl, (el) => {
  changeResize?.disconnect()
  changeResize = null
  if (el && typeof ResizeObserver !== 'undefined') {
    changeResize = new ResizeObserver(() => measureChangeList())
    changeResize.observe(el)
  }
  void nextTick(measureChangeList)
})
watch(
  () => (props.activity.kind === 'change' ? props.activity.files.length : 0),
  () => void nextTick(measureChangeList),
)
onBeforeUnmount(() => { changeResize?.disconnect(); changeResize = null })

const replyNowWarnId = computed(() => `tl-reply-now-warning-${props.activity.id}`)

const running = computed(() => props.activity.kind === 'status' && props.activity.code === 'run_running')
const statusText = computed(() => {
  const a = props.activity
  if (a.kind !== 'status') return ''
  // D: the run in progress line — which AI runs and with which access, each once it is known.
  if (a.code === 'run_running') {
    const access = a.run?.access === 'read_write' ? t('gui.conversation.composer.source.edit')
      : a.run?.access === 'execute' ? t('gui.conversation.composer.source.execute')
      : a.run?.access === 'read' ? t('gui.conversation.composer.source.read_only') : ''
    return [t('gui.conversation.status.run_running'), a.run?.providerName, access].filter(Boolean).join(' · ')
  }
  // the follow-up line, with how many messages wait (text: the count, none when no waiting message is on screen).
  if (a.code === 'follow_up_waiting') {
    const count = Number(a.text ?? 0)
    const head = t('gui.conversation.status.follow_up_waiting')
    return count > 0 ? `${head} · ${t('gui.conversation.status.follow_up_waiting_count', { n: count })}` : head
  }
  // the same line while the call waits for the Flow's card run.
  if (a.code === 'follow_up_flow_waiting') {
    const count = Number(a.text ?? 0)
    const head = t('gui.conversation.status.follow_up_flow_waiting')
    return count > 0 ? `${head} · ${t('gui.conversation.status.follow_up_waiting_count', { n: count })}` : head
  }
  // B: a recorded chat error keeps the wording its notice had.
  const key = a.code ? `gui.conversation.status.${a.code}` : ''
  const noticeKey = a.code ? `gui.conversation.notice.${a.code}` : ''
  const known = key && te(key) ? t(key) : a.chatError && noticeKey && te(noticeKey) ? t(noticeKey) : ''
  if (a.text?.startsWith('timeout') && (a.code === 'run_failed' || a.code === 'run_no_reply')) return `${known} · ${t('gui.conversation.status.run_timeout')} (${a.text})`
  if (known && a.text) return `${known} (${a.text})`
  return known || a.text || a.code || ''
})

// ── the last message of a run that ended without a reply turn ──
/** the preview under a `run_no_reply` line, or null (no message, or not a remote CLI run: the badge stays alone). */
const dying = computed(() => {
  const a = props.activity
  if (a.kind !== 'status' || a.code !== 'run_no_reply' || !a.runResult?.lastMessage) return null
  return dyingMessagePreview(a.runResult.lastMessage, t('gui.conversation.status.dying_work_folder'))
})

const dyingTextEl = ref<HTMLElement | null>(null)
/** original lines the 3-line clamp leaves out, measured on screen; null until the box has a layout. */
const dyingHidden = ref<number | null>(null)
/** before any layout only the lines the character cap kept out of the DOM are known to be missing. */
const dyingMore = computed(() => {
  const preview = dying.value
  if (!preview) return 0
  return dyingHidden.value ?? preview.totalLines - preview.lines.length + (preview.lastLineCut ? 1 : 0)
})

/**
 * the width of the "…" the clamp draws, measured in the paragraph's font by a hidden probe next to it
 * (outside the paragraph, so its size and the ResizeObserver are untouched); 1em when nothing measures.
 */
function ellipsisWidth(el: HTMLElement): number {
  const em = Number.parseFloat(getComputedStyle(el).fontSize) || 11
  const host = el.parentElement
  if (!host) return em
  const probe = document.createElement('span')
  probe.textContent = '…'
  probe.setAttribute('aria-hidden', 'true')
  probe.style.cssText = 'position:absolute;visibility:hidden;white-space:pre;font:inherit;line-height:inherit'
  host.appendChild(probe)
  const width = probe.getBoundingClientRect().width
  probe.remove()
  return width > 0 ? width : em
}

/**
 * counts the lines the clamped paragraph does not show whole (see hiddenDyingLines): folded past the
 * third row, or reaching under the "…" the clamp draws at the end of the third row.
 */
function measureDying(): void {
  const el = dyingTextEl.value
  const preview = dying.value
  if (!el || !preview) return
  const spans = Array.from(el.querySelectorAll<HTMLElement>('.tl-dying-line'))
  const rect = el.getBoundingClientRect()
  const hidden = hiddenDyingLines(preview, spans.map((span) => span.getClientRects()),
    { bottom: rect.bottom, right: rect.right, ellipsis: ellipsisWidth(el) })
  if (hidden != null) dyingHidden.value = hidden
}

// the count follows the box width (panel resize, dock moves) and a box shown after being hidden.
let dyingResize: ResizeObserver | null = null
watch(dyingTextEl, (el) => {
  dyingResize?.disconnect()
  dyingResize = null
  if (el && typeof ResizeObserver !== 'undefined') {
    dyingResize = new ResizeObserver(() => measureDying())
    dyingResize.observe(el)
  }
})
watch(dying, () => {
  dyingHidden.value = null
  void nextTick(measureDying)
})
onMounted(() => { void nextTick(measureDying) })
onBeforeUnmount(() => { dyingResize?.disconnect(); dyingResize = null })

/** [전체 보기]: the existing detail window shows this run (another run's press replaces its content). */
function openDying(): void {
  const a = props.activity
  if (a.kind !== 'status' || !a.runResult) return
  const run = a.runResult
  openAiNotificationDetail({
    run_id: run.runId,
    doc_ref: run.docRef ?? a.chatId ?? null,
    end_reason: run.endReason,
    outcome: run.outcome ?? null,
    provider_name: run.providerName ?? null,
    finished_at: run.finishedAt ?? null,
  })
}

// ── the earlier change C: copy of a failure (same icon, feedback and wording as a message's copy) ──

/** The whole failure text, or '' when this entry is no failure. */
const copyText = computed(() => {
  const a = props.activity
  return a.kind === 'status' && (a.tone === 'warning' || a.tone === 'danger') ? statusText.value : ''
})
const rootEl = ref<HTMLElement | null>(null)
const { copyState, copyLabel, copyIcon, copy } = useCopyFeedback(() => copyText.value, () => rootEl.value)
</script>

<style scoped src="./timelineActivity.css"></style>

<style>
/* PC-like sizes (buttons 28px, file rows 26px), 44px ::after touch areas; the card no longer clips them. */
html[data-device]:not([data-device='desktop']) .tl-act {
  overflow: visible;
}

html[data-device]:not([data-device='desktop']) .tl-act-btn {
  position: relative;
  height: 28px;
  min-width: 40px;
}

html[data-device]:not([data-device='desktop']) .tl-act-btn::after {
  content: '';
  position: absolute;
  inset: -9px -3px; /* 1px border: at least 44×44 */
}

html[data-device]:not([data-device='desktop']) .tl-act-actions {
  margin-top: 10px;
}

/* A file row is one full-width target; its area only closes the 2px gap to the next row. */
html[data-device]:not([data-device='desktop']) .tl-change-file {
  position: relative;
  min-height: 26px;
}

html[data-device]:not([data-device='desktop']) .tl-change-file::after {
  content: '';
  position: absolute;
  inset: -1px 0;
}

html[data-device]:not([data-device='desktop']) .tl-copy {
  position: relative;
}

html[data-device]:not([data-device='desktop']) .tl-copy::after {
  content: '';
  position: absolute;
  inset: -14px; /* 1px border + 13px = 44×44 */
}

/* A status line with ⧉ is 36px, so the areas reach 4px past it (half the 8px gap to the next item). */
html[data-device]:not([data-device='desktop']) .tl-status .tl-copy {
  margin-block: 5px;
}

/* ⧉ right after a button: 15px apart, so the button's area (2px out) and ⧉'s (13px out) only meet. */
html[data-device]:not([data-device='desktop']) .tl-act-btn + .tl-copy,
html[data-device]:not([data-device='desktop']) .tl-act-btn + .tl-sr + .tl-copy {
  margin-left: 9px;
}
</style>
