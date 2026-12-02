<template>
  <!-- a non-message entry of the timeline: a command request,
       a work change (§6) or a status event (§3). It is recorded where it happened and scrolls
       up with the messages after it; nothing here is pinned above the composer.
       the command card shows the server state and its reason code
       and the run change card lists its files, each opening the stored diff. -->
  <div
    v-if="activity.kind === 'command'"
    ref="rootEl"
    class="tl-act tl-act--command"
    data-test="tl-command"
    :data-state="activity.state"
  >
    <div class="tl-act-head">
      <span aria-hidden="true">⌘</span>
      <span>{{ t('gui.conversation.command.title') }}</span>
      <span class="tl-act-state" data-test="tl-command-state">{{ commandStateText }}</span>
      <!-- C: a failed / refused command copies its whole failure (command, path, reason, output). -->
      <button
        v-if="copyText"
        type="button"
        class="tl-copy"
        :class="copyState === 'idle' ? null : `is-${copyState}`"
        data-test="tl-command-copy"
        :data-state="copyState"
        :aria-label="copyLabel"
        :title="copyLabel"
        @click="copyError"
      >{{ copyState === 'done' ? '✓' : copyState === 'failed' ? '✕' : '⧉' }}</button>
      <span v-if="copyState !== 'idle'" class="tl-sr" role="status">{{ copyLabel }}</span>
    </div>
    <div class="tl-act-body">
      <div class="tl-command-line" :title="commandTitle">{{ activity.command }}</div>
      <p v-if="commandReason" class="tl-act-detail" data-test="tl-command-reason">{{ commandReason }}</p>
      <p v-if="activity.detail" class="tl-act-detail">{{ activity.detail }}</p>
      <div class="tl-act-actions">
        <!-- every command card opens its detail in place (one column),
             whatever its state and also read-only: the full command, its output and exit. -->
        <button
          type="button"
          class="tl-act-btn tl-act-btn--detail"
          data-test="tl-command-detail-toggle"
          :aria-expanded="detailOpen"
          :aria-controls="detailId"
          @click="detailOpen = !detailOpen"
        >
          {{ detailOpen ? t('gui.conversation.command.detail.hide') : t('gui.conversation.command.detail.show') }}
        </button>
        <template v-if="decidable || busy">
          <button
            type="button"
            class="tl-act-btn tl-act-btn--reject"
            data-test="tl-command-reject"
            :disabled="busy || readOnly"
            @click="emit('decide', 'reject')"
          >
            {{ t('gui.conversation.command.reject') }}
          </button>
          <button
            type="button"
            class="tl-act-btn tl-act-btn--ok"
            data-test="tl-command-approve"
            :disabled="busy || readOnly"
            @click="emit('decide', 'approve')"
          >
            {{ t('gui.conversation.command.approve') }}
          </button>
        </template>
      </div>
      <div v-if="detailOpen" :id="detailId" class="tl-cmd-detail" data-test="tl-command-detail">
        <dl class="tl-cmd-meta">
          <dt>{{ t('gui.conversation.command.detail.command') }}</dt>
          <dd><pre class="tl-cmd-pre" data-test="tl-command-detail-command">{{ activity.command }}</pre></dd>
          <template v-if="activity.cwd">
            <dt>{{ t('gui.conversation.command.detail.cwd') }}</dt>
            <dd class="tl-cmd-mono" data-test="tl-command-detail-cwd">{{ activity.cwd }}</dd>
          </template>
          <dt>{{ t('gui.conversation.command.detail.state') }}</dt>
          <dd data-test="tl-command-detail-state">{{ commandStateText }}</dd>
          <dt>{{ t('gui.conversation.command.detail.exit_code') }}</dt>
          <dd class="tl-cmd-mono" data-test="tl-command-detail-exit">
            {{ activity.exitCode != null ? activity.exitCode : t('gui.conversation.command.detail.none') }}
          </dd>
          <template v-if="activity.durationMs != null">
            <dt>{{ t('gui.conversation.command.detail.duration') }}</dt>
            <dd data-test="tl-command-detail-duration">{{ formatDuration(activity.durationMs) }}</dd>
          </template>
          <template v-if="errorLines.length">
            <dt>{{ t('gui.conversation.command.detail.error') }}</dt>
            <dd class="tl-cmd-error" data-test="tl-command-detail-error">
              <div v-for="line in errorLines" :key="line">{{ line }}</div>
            </dd>
          </template>
        </dl>
        <p v-if="outputNotice" class="tl-cmd-notice" data-test="tl-command-detail-no-output">{{ outputNotice }}</p>
        <template v-else>
          <section v-for="stream in streams" :key="stream.name" class="tl-cmd-stream" :data-test="`tl-command-detail-${stream.name}`">
            <div class="tl-cmd-stream-head">
              <span>{{ stream.name }}</span>
              <span v-if="stream.truncated" class="tl-cmd-cut" :data-test="`tl-command-detail-${stream.name}-truncated`">
                {{ t('gui.conversation.command.detail.truncated') }}
              </span>
            </div>
            <pre v-if="stream.text" class="tl-cmd-pre tl-cmd-out">{{ stream.text }}</pre>
            <p v-else class="tl-cmd-empty">{{ t('gui.conversation.command.detail.empty') }}</p>
          </section>
        </template>
      </div>
    </div>
  </div>

  <div v-else-if="activity.kind === 'change'" class="tl-act tl-act--change" data-test="tl-change">
    <!-- flowgate.v02test.0126 (0073 #41): with more than 5 files the whole header is the fold button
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
           a fade while rows remain below and a 「N개 더」 line under it (the app-wide thin dark scrollbar hid it). -->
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
  <!-- F107-14: one root for the line and its last-message box; `display: contents` keeps both laid out as before. -->
  <div
    ref="rootEl"
    class="tl-status"
    :class="[`tl-status--${activity.tone}`, { 'tl-status--running': running, 'tl-status--flow-wait': activity.code === 'follow_up_flow_waiting' }]"
    data-test="tl-status"
    :data-code="activity.code ?? undefined"
    role="status"
  >
    <!-- flowgate.v02gui.0026: the run in progress looks like the question policy conversation's "AI가 답하는 중…". -->
    <span v-if="running" class="tl-dots" data-test="tl-running-dots" aria-hidden="true"><i /><i /><i /></span>
    <!-- flowgate.v02test.0067 #46: messages wait for the answer after the current one. -->
    <span v-if="activity.code === 'follow_up_waiting'" data-test="tl-follow-up" aria-hidden="true">⏳</span>
    <!-- flowgate.v02test.0067 #2: an edit / edit-once / execute call waits for the card's run of the Flow. -->
    <span v-if="activity.code === 'follow_up_flow_waiting'" data-test="tl-flow-wait" aria-hidden="true">⏳</span>
    <span class="tl-status-text">{{ statusText }}</span>
    <!-- flowgate.v02test.0067 #2: [중지] gives up the wait only; the card's run goes on. -->
    <button
      v-if="activity.code === 'follow_up_flow_waiting' && !readOnly"
      type="button"
      class="tl-act-btn tl-act-btn--cancel-wait"
      data-test="tl-flow-wait-cancel"
      :title="t('gui.conversation.status.follow_up_flow_cancel_title')"
      @click="emit('cancel-wait')"
    >{{ t('gui.conversation.status.follow_up_flow_cancel') }}</button>
    <!-- flowgate.v02test.0067 card 3: drop the running answer now and answer again with the waiting messages. -->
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
      @click="copyError"
    >{{ copyState === 'done' ? '✓' : copyState === 'failed' ? '✕' : '⧉' }}</button>
    <span v-if="copyState !== 'idle'" class="tl-sr" role="status">{{ copyLabel }}</span>
  </div>
  <!-- F107-14: a remote CLI run that ended without a reply turn left its last message on the run record only.
       Its content lines (marks removed, secrets and local paths masked) run on as one paragraph clamped to
       3 screen lines; "… 외 n줄" counts the original lines the clamp does not show whole (measured). The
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
import { copyToClipboard } from '../../core/interaction/clipboard'
import { formatTimelineTime, summarizeChange } from './timeline'
import { isChangeFoldable, isChangeOpen, toggleChangeOpen } from './changeFold'
import { dyingMessagePreview, hiddenDyingLines } from './dyingMessage'
import { openAiNotificationDetail } from '@/features/designer/top/notifications/aiNotificationDetailWindow'
import type { CommandDecision, TimelineActivityEntry } from './types'

const props = defineProps<{
  activity: TimelineActivityEntry
  /** A decision for this command is in flight. */
  busy?: boolean
  readOnly?: boolean
  /**
   * flowgate.v02test.0067 card 3: the [지금 멈추고 다시 답하기] of the follow-up line (code `follow_up_waiting`). Given only
   * while a message waits; `stopping`: it was pressed and the stop is under way; `editsFiles`: the running call may
   * edit files, so the button warns that a stop can leave an edit half done.
   */
  replyNow?: { stopping: boolean; editsFiles: boolean }
}>()

const emit = defineEmits<{
  'reply-now': []
  'cancel-wait': []
  decide: [decision: CommandDecision]
  'open-change': []
  'open-file': [runId: string, path: string]
}>()

const { t, te } = useI18n()

const summary = computed(() =>
  summarizeChange(props.activity.kind === 'change' ? props.activity : { files: [], filesChanged: 0, insertions: null, deletions: null }),
)

/** [승인]/[거절] only for a pending request this user was not refused on (D0006 §6.1, §6.2). */
const decidable = computed(
  () => props.activity.kind === 'command' && props.activity.state === 'pending_approval' && !props.activity.decisionForbidden,
)

const commandTitle = computed(() => {
  const a = props.activity
  if (a.kind !== 'command') return ''
  return a.cwd ? `${a.command}\n(${a.cwd})` : a.command
})

const commandStateText = computed(() => {
  const a = props.activity
  if (a.kind !== 'command') return ''
  const key = `gui.conversation.command.state.${a.state}`
  return te(key) ? t(key) : a.state
})

// flowgate.v02test.0126 (0073 #41): the fold state of a change card lives outside this component (per run id).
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

const detailOpen = ref(false)
const detailId = computed(() => `tl-command-detail-${props.activity.id}`)
const replyNowWarnId = computed(() => `tl-reply-now-warning-${props.activity.id}`)

/** Every reason the server gave for the outcome, the raw code next to its wording. */
const errorLines = computed(() => {
  const a = props.activity
  if (a.kind !== 'command') return []
  const lines: string[] = []
  if (a.state === 'rejected' && a.rejectedBy) lines.push(t(`gui.conversation.command.rejected_by.${a.rejectedBy}`))
  if (a.timedOut) lines.push(t('gui.conversation.command.detail.timed_out'))
  if (a.errorCode) {
    const key = `gui.conversation.command.reason.${a.errorCode}`
    lines.push(te(key) ? `${t(key)} (${a.errorCode})` : a.errorCode)
  }
  return lines
})

/** A command that never started has no output, which is not the same as an empty output. */
const outputNotice = computed(() => {
  const a = props.activity
  if (a.kind !== 'command') return ''
  if (a.state === 'running') return t('gui.conversation.command.detail.running')
  if (a.startedAt) return ''
  if (a.state === 'pending_approval' || a.state === 'approving' || a.state === 'rejecting' || a.state === 'approved') {
    return t('gui.conversation.command.detail.not_started')
  }
  // A failure before the start can still have stored its message on stderr.
  if (a.stdout || a.stderr) return ''
  return t('gui.conversation.command.detail.not_run')
})

const streams = computed(() => {
  const a = props.activity
  if (a.kind !== 'command') return []
  return [
    { name: 'stdout', text: a.stdout ?? '', truncated: !!a.stdoutTruncated },
    { name: 'stderr', text: a.stderr ?? '', truncated: !!a.stderrTruncated },
  ]
})

function formatDuration(ms: number): string {
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(ms < 10000 ? 2 : 1)} s`
}

/** The card's wording comes from the server's state and reason code, never from a guess. */
const commandReason = computed(() => {
  const a = props.activity
  if (a.kind !== 'command') return ''
  if (a.state === 'rejected' && a.rejectedBy) return t(`gui.conversation.command.rejected_by.${a.rejectedBy}`)
  if (a.errorCode) {
    const key = `gui.conversation.command.reason.${a.errorCode}`
    return te(key) ? t(key) : a.errorCode
  }
  if ((a.state === 'failed' || a.state === 'succeeded') && a.exitCode != null) return t('gui.conversation.command.exit_code', { code: a.exitCode })
  return ''
})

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
  // flowgate.v02test.0067 #46: the follow-up line, with how many messages wait (text: the count, none when no waiting message is on screen).
  if (a.code === 'follow_up_waiting') {
    const count = Number(a.text ?? 0)
    const head = t('gui.conversation.status.follow_up_waiting')
    return count > 0 ? `${head} · ${t('gui.conversation.status.follow_up_waiting_count', { n: count })}` : head
  }
  // flowgate.v02test.0067 #2: the same line while the call waits for the Flow's card run.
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

// ── F107-14: the last message of a run that ended without a reply turn ──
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
const FAILED_COMMANDS = new Set(['failed', 'timed_out', 'cancelled', 'rejected'])

/** The whole failure text, or '' when this entry is no failure. */
const copyText = computed(() => {
  const a = props.activity
  if (a.kind === 'status') return a.tone === 'warning' || a.tone === 'danger' ? statusText.value : ''
  if (a.kind !== 'command') return ''
  const failed = FAILED_COMMANDS.has(a.state) || !!a.errorCode || !!a.timedOut || (a.exitCode != null && a.exitCode !== 0)
  if (!failed) return ''
  const lines = [`${t('gui.conversation.command.title')}: ${commandStateText.value}`]
  if (commandReason.value) lines.push(commandReason.value)
  lines.push(`${t('gui.conversation.command.detail.command')}: ${a.command}`)
  if (a.cwd) lines.push(`${t('gui.conversation.command.detail.cwd')}: ${a.cwd}`)
  if (a.exitCode != null) lines.push(`${t('gui.conversation.command.detail.exit_code')}: ${a.exitCode}`)
  for (const line of errorLines.value) if (line !== commandReason.value) lines.push(line)
  if (a.detail) lines.push(a.detail)
  if (a.stderr) lines.push(`stderr:\n${a.stderr}`)
  if (a.stdout) lines.push(`stdout:\n${a.stdout}`)
  return lines.join('\n')
})

type CopyState = 'idle' | 'done' | 'failed'
const rootEl = ref<HTMLElement | null>(null)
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

function resetCopyFeedback(): void {
  copyAttempt += 1
  if (copyTimer !== null) clearTimeout(copyTimer)
  copyTimer = null
  copyState.value = 'idle'
}

watch(copyText, resetCopyFeedback)
onBeforeUnmount(resetCopyFeedback)

async function copyError(): Promise<void> {
  const attempt = ++copyAttempt
  const copied = await copyToClipboard(copyText.value, rootEl.value)
  if (attempt !== copyAttempt) return
  copyState.value = copied ? 'done' : 'failed'
  if (copyTimer !== null) clearTimeout(copyTimer)
  copyTimer = setTimeout(() => {
    copyTimer = null
    copyState.value = 'idle'
  }, 1500)
}
</script>

<style scoped>
.tl-act {
  margin: 0 4px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-control-surface-flat);
  overflow: hidden;
  /* a direct child of the column-flex .conv-log must never be
     shrunk below its content height (overflow:hidden would clip it to ~2px). */
  flex-shrink: 0;
}

.tl-act--command {
  border-color: var(--fg2-status-warning-border);
  background: var(--fg2-status-warning-bg);
}

.tl-act--change {
  border-color: var(--fg2-status-success-border);
  background: var(--fg2-status-success-bg);
}

.tl-act-head {
  height: 29px;
  padding: 0 8px;
  display: flex;
  align-items: center;
  gap: 6px;
  border-bottom: 1px solid var(--fg2-line);
  font-size: 11px;
  font-weight: 700;
}

.tl-act--command .tl-act-head {
  color: var(--fg2-status-warning-fg);
}

.tl-act--change .tl-act-head {
  color: var(--fg2-status-success-fg);
}

.tl-act-state {
  margin-left: auto;
  font-size: 10px;
  font-weight: 600;
  opacity: 0.85;
}

.tl-act-body {
  padding: 7px 8px;
  font-size: 11px;
  line-height: 1.42;
  color: var(--fg2-muted);
}

.tl-command-line {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 10.5px;
  color: var(--fg2-text);
  background: var(--fg2-bg);
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius-sm);
  padding: 5px 6px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tl-act-detail {
  margin: 5px 0 0;
  white-space: pre-wrap;
  word-break: break-word;
}

.tl-act-actions {
  display: flex;
  justify-content: flex-end;
  gap: 5px;
  margin-top: 6px;
}

.tl-act-btn {
  height: 24px;
  padding: 0 8px;
  border: 1px solid var(--fg2-status-info-border);
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-status-info-bg);
  color: var(--fg2-status-info-fg);
  font: inherit;
  font-size: 10.5px;
  cursor: pointer;
}

.tl-act-btn:disabled {
  cursor: not-allowed;
  opacity: var(--fg2-control-disabled-opacity);
}

.tl-act-btn:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

.tl-act-btn--detail {
  margin-right: auto;
  border-color: var(--fg2-line-strong);
  background: var(--fg2-bg);
  color: var(--fg2-text);
}

.tl-act-btn--detail[aria-expanded='true'] {
  border-color: var(--fg2-status-info-border);
  background: var(--fg2-status-info-bg);
  color: var(--fg2-status-info-fg);
}

.tl-cmd-detail {
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px solid var(--fg2-line);
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.tl-cmd-meta {
  margin: 0;
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 3px 8px;
  align-items: baseline;
}

.tl-cmd-meta dt {
  font-weight: 600;
  color: var(--fg2-muted);
  white-space: nowrap;
}

.tl-cmd-meta dd {
  margin: 0;
  min-width: 0;
  color: var(--fg2-text);
  overflow-wrap: anywhere;
}

.tl-cmd-mono,
.tl-cmd-pre {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 10.5px;
}

.tl-cmd-pre {
  margin: 0;
  padding: 5px 6px;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-bg);
  color: var(--fg2-text);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.tl-cmd-out {
  max-height: 240px;
  overflow: auto;
}

.tl-cmd-meta dd.tl-cmd-error {
  color: var(--fg2-status-danger-fg);
}

.tl-cmd-stream {
  min-width: 0;
}

.tl-cmd-stream-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 2px;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 10px;
  font-weight: 700;
  color: var(--fg2-muted);
}

.tl-cmd-cut {
  font-family: inherit;
  font-weight: 600;
  color: var(--fg2-status-warning-fg);
}

.tl-cmd-empty,
.tl-cmd-notice {
  margin: 0;
  color: var(--fg2-muted);
  font-style: italic;
}

.tl-act-btn--ok {
  border-color: var(--fg2-status-success-border);
  background: var(--fg2-status-success-bg);
  color: var(--fg2-status-success-fg);
}

.tl-act-btn--reject {
  border-color: var(--fg2-status-danger-border);
  background: var(--fg2-status-danger-bg);
  color: var(--fg2-status-danger-fg);
}

.tl-change-stats {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}

.tl-stat {
  flex: 0 0 auto;
  padding: 2px 5px;
  border-radius: 4px;
  background: var(--fg2-status-success-bg);
  color: var(--fg2-status-success-fg);
}

.tl-stat--del {
  background: var(--fg2-status-danger-bg);
  color: var(--fg2-status-danger-fg);
}

.tl-change-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tl-change-files {
  list-style: none;
  margin: 5px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.tl-change-scroll {
  position: relative;
}

/* 0126 (0073 #41): an unfolded card's list scrolls inside, the card never grows past it.
   The height stops in the middle of the 10th row (row pitch ≈ 20.9px: 18.9px row + 2px gap), so a half-cut row shows
   there is more. The app-wide `* { scrollbar-width: thin }` made Chromium drop the 12px ::-webkit-scrollbar and draw a
   thin dark bar that vanished on this card; this list draws a full-width, high-contrast bar of its own (as the AI base
   select list does) and keeps its gutter. */
.tl-change-files--scroll {
  max-height: 197px;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-width: auto;
  scrollbar-color: var(--fg2-muted) var(--fg2-bg);
  scrollbar-gutter: stable;
}

/* 0126: a fade over the bottom of the list while rows remain below; gone at the end. */
.tl-change-scroll.is-more::after {
  content: '';
  position: absolute;
  left: 0;
  right: var(--tl-change-sb, 0px);
  bottom: 0;
  height: 26px;
  background: linear-gradient(to bottom, transparent, var(--fg2-bg));
  opacity: 0.85;
  pointer-events: none;
}

.tl-change-more {
  margin-top: 3px;
  font-size: 10px;
  color: var(--fg2-status-success-fg);
}

/* 0126 (0073 #41): the fold header is a <button> that must look exactly like the plain header of a small card. */
button.tl-change-fold {
  width: 100%;
  margin: 0;
  border: 0;
  border-bottom: 1px solid var(--fg2-line);
  background: transparent;
  color: inherit;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}

button.tl-change-fold:hover {
  background: var(--fg2-bg);
}

button.tl-change-fold:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}

.tl-fold-caret {
  display: inline-block;
  transition: transform 0.12s;
}

.tl-fold-caret.is-open {
  transform: rotate(90deg);
}

.tl-change-file {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 2px 4px;
  border: 0;
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: var(--fg2-text);
  font: inherit;
  font-size: 10.5px;
  text-align: left;
  cursor: pointer;
}

.tl-change-file:hover,
.tl-change-file[aria-expanded='true'] {
  background: var(--fg2-bg);
}

.tl-change-file:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

.tl-file-status {
  flex: 0 0 auto;
  width: 12px;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-weight: 700;
  color: var(--fg2-status-success-fg);
}

.tl-file-status[data-status='D'] {
  color: var(--fg2-status-danger-fg);
}

.tl-file-path {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tl-file-nums {
  flex: 0 0 auto;
  color: var(--fg2-muted);
}

.tl-status {
  align-self: center;
  max-width: 92%;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius-pill);
  font-size: 10.5px;
  color: var(--fg2-muted);
}

.tl-status--success {
  color: var(--fg2-status-success-fg);
  border-color: var(--fg2-status-success-border);
}

.tl-status--flow-wait {
  border-color: var(--fg2-status-warning-border);
  background: var(--fg2-status-warning-bg);
  color: var(--fg2-status-warning-fg);
}
.tl-status--warning {
  color: var(--fg2-status-warning-fg);
  border-color: var(--fg2-status-warning-border);
}

.tl-status--danger {
  color: var(--fg2-status-danger-fg);
  border-color: var(--fg2-status-danger-border);
}

.tl-status-text {
  min-width: 0;
  overflow-wrap: anywhere;
}

/* same look as the question policy conversation (QuestionPolicyPanel .qp-thinking / .qp-dots). */
.tl-status--running {
  align-self: flex-start;
  padding: 2px 4px;
  border-color: transparent;
  font-size: 11px;
}

.tl-dots {
  flex: 0 0 auto;
  display: inline-flex;
  gap: 3px;
}

.tl-dots i {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--fg2-violet, currentColor);
  animation: tl-blink 1.2s infinite ease-in-out;
}

.tl-dots i:nth-child(2) {
  animation-delay: 0.2s;
}

.tl-dots i:nth-child(3) {
  animation-delay: 0.4s;
}

@keyframes tl-blink {
  0%, 80%, 100% { opacity: 0.25; }
  40% { opacity: 1; }
}

@media (prefers-reduced-motion: reduce) {
  .tl-dots i { animation: none; opacity: 0.6; }
}

.tl-status-time {
  flex: 0 0 auto;
  color: var(--fg2-muted-2);
}

.tl-status-group {
  display: contents;
}

/* F107-14: the last-message box under the no-reply badge — at most 3 lines, never expanded in place. */
.tl-dying {
  align-self: center;
  box-sizing: border-box;
  width: min(92%, 560px);
  padding: 6px 9px;
  border: 1px solid var(--fg2-status-warning-border);
  border-radius: 8px;
  background: var(--fg2-status-warning-bg);
  color: var(--fg2-status-warning-fg);
  font-size: 11px;
}

.tl-dying-head {
  margin-bottom: 3px;
  font-weight: 600;
}

.tl-dying-text {
  display: -webkit-box;
  margin: 0;
  overflow: hidden;
  max-height: calc(1.45em * 3);
  line-height: 1.45;
  white-space: normal;
  overflow-wrap: anywhere;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
  line-clamp: 3;
}

.tl-dying-foot {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 4px;
}

.tl-dying-more {
  margin-right: auto;
  color: var(--fg2-muted);
}

/* C: the message copy button (TimelineMessage .tl-copy), same look and feedback. */
.tl-copy {
  flex-shrink: 0;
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

.tl-act-state + .tl-copy {
  margin-left: 2px;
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

.tl-sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}
</style>
