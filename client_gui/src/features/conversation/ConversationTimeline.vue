<template>
  <!-- the one chronological conversation flow: messages,
       commands per AI run, work changes and status events in a single scrolling log. -->
  <div ref="scrollEl" class="conv-log" data-test="conv-log" @scroll.passive="onScroll">
    <template v-if="status === 'loading' || status === 'error'">
      <p v-if="status === 'loading'" class="conv-log-state" data-test="conv-log-loading">{{ t('gui.conversation.timeline.loading') }}</p>
      <p v-else class="conv-log-state conv-log-state--error" data-test="conv-log-error">
        {{ t('gui.conversation.timeline.load_failed') }}
        <button type="button" class="conv-log-retry" @click="emit('reload')">{{ t('gui.conversation.retry') }}</button>
      </p>
      <!-- this client's own messages not stored yet (the first message of a chat that is opening,
           or whose opening failed) stay visible under the line: Sending, or failed. Their retry waits for the chat to be
           open (the line's Retry first). -->
      <TimelineMessage
        v-for="item in localMessages"
        :key="item.key"
        :turn="item.turn"
        :pending="item.pending"
        :failed="item.failed"
        :failure="item.failure ?? null"
        :resend-at="item.resendAt"
        :read-only="true"
      />
    </template>
    <template v-else>
      <!-- Earlier turns are fetched on demand; never the whole conversation at once. -->
      <button
        v-if="hasMoreBefore"
        type="button"
        class="conv-older"
        data-test="conv-older"
        :disabled="loadingOlder"
        @click="loadOlderKeepingScroll"
      >
        {{ loadingOlder ? t('gui.conversation.timeline.loading_older') : t('gui.conversation.timeline.load_older') }}
      </button>
      <p v-if="items.length === 0" class="conv-log-state" data-test="conv-log-empty">{{ emptyText }}</p>
      <template v-for="item in items" :key="item.key">
        <!-- The line sits where sending actually starts: above the checkpoint message (from this message), below it
             (from the next message). Same words both ways; only the place differs. It is drawn only next to a message
             on screen: the session reads older pages until the checkpoint message is loaded. -->
        <div
          v-if="isCheckpointItem(item) && checkpointKindOf === 'include'"
          class="conv-boundary conv-checkpoint"
          data-test="conv-checkpoint"
          data-kind="include"
        >
          <span>{{ t('gui.conversation.checkpoint.line') }}</span>
          <button v-if="canCheckpoint" type="button" class="conv-checkpoint-clear" :disabled="checkpointBusy" @click="emit('checkpoint', null)">
            {{ t('gui.conversation.checkpoint.clear') }}
          </button>
        </div>
        <div v-if="item.kind === 'boundary'" class="conv-boundary" data-test="conv-boundary">
          <span>{{ t('gui.conversation.timeline.read_boundary') }}</span>
        </div>
        <TimelineMessage
          v-else-if="item.kind === 'message'"
          :turn="item.turn"
          :pending="item.pending"
          :failed="item.failed"
          :failure="item.failure ?? null"
          :resend-at="item.resendAt"
          :waiting="item.waiting === true"
          :read-only="readOnly"
          :can-checkpoint="canCheckpoint"
          :checkpoint-kind="isCheckpointItem(item) ? checkpointKindOf : null"
          :checkpoint-busy="checkpointBusy"
          :my-participant-key="myParticipantKey"
          :kind-choice="item.key === kindChoiceKey"
          :edge-allow-blocked="edgeAllowBlocked"
          @edge-allow="(seq) => emit('edge-allow', seq)"
          @kind-choice-close="closeKindChoice(item.key)"
          @mutate="(seq, body, done, version) => emit('mutate', seq, body, done, version)"
          :class="{ 'is-unsent': isUnsent(item) }"
          @retry="item.localId && emit('retry', item.localId)"
          @checkpoint="(seq, kind) => (seq == null ? emit('checkpoint', null) : emit('checkpoint', seq, kind))"
        />
        <template v-else-if="item.kind === 'attachments' || item.kind === 'evidence_deletes'">
          <TimelineFileRequests
            v-for="group in fileRequestGroups(item.activity)"
            :key="group.id"
            :group="group"
            @open-list="fileRequests.openList(group)"
          />
        </template>
        <TimelineCommands
          v-else-if="item.kind === 'commands'"
          :group="item.activity"
          :active-run-id="activeRunId ?? null"
          :deciding="deciding"
          :read-only="readOnly"
          @decide="(commandId, decision) => emit('decide', commandId, decision)"
          @open-list="emit('open-commands', item.activity)"
        />
        <TimelineCaseSelfCheck
          v-else-if="item.kind === 'case_self_check'"
          :activity="item.activity"
          :read-only="readOnly"
          @decide="(requestId, decision, done) => emit('decide-self-check', requestId, decision, done)"
        />
        <TimelineActivity
          v-else
          :activity="item.activity"
          :read-only="readOnly"
          :reply-now="item.kind === 'status' && item.activity.code === 'follow_up_waiting' ? replyNow : undefined"
          @reply-now="emit('reply-now')"
          @cancel-wait="emit('cancel-wait')"
          @open-change="item.kind === 'change' && emit('open-change', item.activity)"
          @open-file="(runId, path) => emit('open-file', runId, path)"
        />
        <div
          v-if="isCheckpointItem(item) && checkpointKindOf === 'exclude'"
          class="conv-boundary conv-checkpoint"
          data-test="conv-checkpoint"
          data-kind="exclude"
        >
          <span>{{ t('gui.conversation.checkpoint.line') }}</span>
          <button v-if="canCheckpoint" type="button" class="conv-checkpoint-clear" :disabled="checkpointBusy" @click="emit('checkpoint', null)">
            {{ t('gui.conversation.checkpoint.clear') }}
          </button>
        </div>
      </template>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import TimelineActivity from './TimelineActivity.vue'
import TimelineCaseSelfCheck from './TimelineCaseSelfCheck.vue'
import TimelineCommands from './TimelineCommands.vue'
import TimelineFileRequests from './TimelineFileRequests.vue'
import TimelineMessage from './TimelineMessage.vue'
import { commandGroupView, type CommandGroup } from './commandGroup'
import type { FileRequestGroup } from './fileRequestGroup'
import { kindChoiceCandidate, kindChoiceSuperseded } from './kindChoice'
import type { SendFailure, TimelineItem } from './timeline'
import type { CheckpointKind, CommandDecision, FileRequestActivity, WorkChangeActivity } from './types'
import { FILE_REQUESTS, useFileRequests } from './useFileRequests'

const props = defineProps<{
  items: TimelineItem[]
  status: string
  hasMoreBefore: boolean
  loadingOlder: boolean
  deciding: readonly string[]
  /** The run in progress in this chat: its commands stay "running" until it ends. */
  activeRunId?: string | null
  emptyText: string
  /** Changes when another chat opens: the log jumps to its newest entry. */
  chatId: string | null
  readOnly?: boolean
  /** the state of the follow-up line's [Stop now and answer again] (none: no waiting message). */
  replyNow?: { stopping: boolean; editsFiles: boolean }
  /**
   * the chat's context checkpoint (message seq, kind) and whether it can be changed here. The
   * panel passes null while the context setting is not "체크포인트 사용" (nothing is drawn then).
   */
  checkpointSeq?: number | null
  checkpointKind?: CheckpointKind | null
  canCheckpoint?: boolean
  checkpointBusy?: boolean
  myParticipantKey?: string | null
  /**
   * the card kind choice row is not drawn now — the chat's AI call or the Flow runs.
   * (Read only is `readOnly`; whether the card may switch at all is the container's host, asked by the message.)
   */
  kindChoiceBlocked?: boolean
  /** [Allow this time] under a blocked answer cannot be pressed now. */
  edgeAllowBlocked?: boolean
}>()

const emit = defineEmits<{
  'load-older': []
  reload: []
  retry: [localId: string]
  decide: [commandId: string, decision: CommandDecision]
  'decide-self-check': [requestId: string, decision: CommandDecision, done: (failure: SendFailure | null) => void]
  'edge-allow': [seq: number]
  'reply-now': []
  /** [Stop] of the «Answer continues after the card run» line (gives up the wait only). */
  'cancel-wait': []
  'open-commands': [group: CommandGroup]
  'open-change': [activity: WorkChangeActivity]
  'open-file': [runId: string, path: string]
  read: [seq: number]
  mutate: [seq: number, body: string | null, done: (ok: boolean, error?: string) => void, version: number]
  checkpoint: [seq: number | null, kind?: CheckpointKind]
}>()

// the messages of this client still on their way or failed (no server seq).
const localMessages = computed(() =>
  props.items.filter((item): item is Extract<TimelineItem, { kind: 'message' }> => item.kind === 'message' && item.localId !== null),
)

const checkpointKindOf = computed<CheckpointKind>(() => (props.checkpointKind === 'exclude' ? 'exclude' : 'include'))

// the one message that may draw the card kind choice row — the latest AI answer with a
// marker when no person's message follows it. A row closed (Keep as is, a switch) or passed by a person's message is never
// drawn again while this log lives, even if that message is deleted later; nothing of it is stored on the server.
const kindChoiceClosed = ref(new Set<string>())
const kindChoiceId = (key: string) => `${props.chatId ?? ''}\n${key}`

function closeKindChoice(key: string): void {
  if (kindChoiceClosed.value.has(kindChoiceId(key))) return
  kindChoiceClosed.value = new Set([...kindChoiceClosed.value, kindChoiceId(key)])
}

watch(
  () => kindChoiceSuperseded(props.items),
  (keys) => {
    for (const key of keys) closeKindChoice(key)
  },
  { immediate: true },
)

const kindChoiceKey = computed<string | null>(() => {
  if (props.readOnly || props.kindChoiceBlocked) return null
  const key = kindChoiceCandidate(props.items)
  return key && !kindChoiceClosed.value.has(kindChoiceId(key)) ? key : null
})

function isCheckpointItem(item: TimelineItem): boolean {
  return item.kind === 'message' && props.checkpointSeq != null && item.turn.seq === props.checkpointSeq && !item.pending
}

// A stored message above the line is not sent to the AI: it is dimmed (the line alone says where sending starts).
function isUnsent(item: TimelineItem): boolean {
  const seq = props.checkpointSeq
  if (seq == null || item.kind !== 'message' || item.pending || item.turn.seq <= 0) return false
  return checkpointKindOf.value === 'exclude' ? item.turn.seq <= seq : item.turn.seq < seq
}

const { t } = useI18n()

// L0004 §1-5 screen parameters (same values as the v0.1 ConversationView).
const PREPEND_TRIGGER_PX = 60
const PINNED_SLACK_PX = 80
const VIEWED_DEBOUNCE_MS = 1000

const scrollEl = ref<HTMLElement | null>(null)
let pinned = true
let viewedTimer: ReturnType<typeof setTimeout> | null = null
// A: an earlier page is being put in front of the log. Its entries are not new: the reader keeps
// their place (loadOlderKeepingScroll adds the prepended height back), and the tail rule below must not pin the log
// to the bottom over that correction — the v0.1 ConversationView never pinned while loading older turns.
let prepending = false
// (stg check): the log's own box changes size without any new entry — the window gets lower, the
// composer grows, the panel narrows and bubbles re-wrap. Its scrollTop stays where it was, so a reader at the bottom
// was left with a gap and the last message hidden. A ResizeObserver puts that reader back at the bottom; someone
// scrolled up keeps their place. `observedSize` is the last size the observer handled ('' until it is observing).
let resizeObserver: ResizeObserver | null = null
let observedSize = ''

function sizeOf(el: HTMLElement): string {
  return `${el.clientWidth}x${el.clientHeight}`
}

function onResize(): void {
  const el = scrollEl.value
  if (!el) return
  const size = sizeOf(el)
  if (size === observedSize) return
  observedSize = size
  if (pinned && !prepending && !props.loadingOlder) el.scrollTop = el.scrollHeight
}

function isPinnedToBottom(): boolean {
  const el = scrollEl.value
  if (!el) return true
  return el.scrollHeight - el.scrollTop - el.clientHeight < PINNED_SLACK_PX
}

function scrollToBottom(): void {
  const pin = () => {
    const el = scrollEl.value
    if (el) el.scrollTop = el.scrollHeight
  }
  void nextTick(() => {
    pin()
    // Wrapped bubbles may not have their final height at nextTick; re-pin after paint.
    if (typeof requestAnimationFrame === 'function') requestAnimationFrame(() => requestAnimationFrame(pin))
  })
}

/** Scroll-up paging keeps the reader's place: the prepended height is added back. */
async function loadOlderKeepingScroll(): Promise<void> {
  if (prepending) return
  const el = scrollEl.value
  const heightBefore = el?.scrollHeight ?? 0
  const topBefore = el?.scrollTop ?? 0
  prepending = true
  try {
    emit('load-older')
    await new Promise<void>((resolve) => {
      const stop = watch(
        () => props.loadingOlder,
        (busy) => {
          if (!busy) {
            stop()
            resolve()
          }
        },
      )
      // The request may already have finished (or not started for want of history).
      setTimeout(() => {
        if (!props.loadingOlder) {
          stop()
          resolve()
        }
      }, 0)
    })
    await nextTick()
    const target = scrollEl.value
    if (target) target.scrollTop = topBefore + (target.scrollHeight - heightBefore)
  } finally {
    prepending = false
    pinned = isPinnedToBottom()
  }
}

/**
 * Highest seq whose bubble bottom is inside the viewport (L0004 §2-8).
 *
 * Both edges are read from getBoundingClientRect so they share the viewport coordinate
 * system. offsetTop is relative to the node's offsetParent, not to this (unpositioned)
 * scroller, so comparing it with scrollTop broke as soon as the panel sat lower in the page.
 */
function highestVisibleSeq(): number {
  const el = scrollEl.value
  if (!el) return 0
  const limit = el.getBoundingClientRect().top + el.clientTop + el.clientHeight
  let best = 0
  for (const node of Array.from(el.querySelectorAll<HTMLElement>('[data-seq]'))) {
    const seq = Number(node.dataset.seq ?? 0)
    if (seq && node.getBoundingClientRect().bottom <= limit + 1) best = Math.max(best, seq)
  }
  return best
}

function scheduleRead(): void {
  if (viewedTimer !== null) clearTimeout(viewedTimer)
  viewedTimer = setTimeout(() => {
    viewedTimer = null
    if (typeof document !== 'undefined' && document.hidden) return
    const seq = highestVisibleSeq()
    if (seq > 0) emit('read', seq)
  }, VIEWED_DEBOUNCE_MS)
}

function onScroll(): void {
  const el = scrollEl.value
  // A scroll the browser fires for a size change the observer has not handled yet (scrollTop clamped) does not count
  // as the reader leaving the bottom: onResize re-pins right after.
  const resizing = !!el && observedSize !== '' && sizeOf(el) !== observedSize
  if (!(resizing && pinned)) pinned = isPinnedToBottom()
  if (el && el.scrollTop <= PREPEND_TRIGGER_PX && props.hasMoreBefore && !props.loadingOlder) void loadOlderKeepingScroll()
  scheduleRead()
}

// A new entry follows the tail only for a reader already at the bottom; someone scrolled
// up into history is never yanked down.
watch(
  () => props.items.length,
  (length, before) => {
    if (!prepending && !props.loadingOlder && (pinned || (before ?? 0) === 0)) scrollToBottom()
    if (length > 0) scheduleRead()
  },
)

// The panel's file requests; a timeline on its own shows the lines without decisions.
const fileRequests = inject(FILE_REQUESTS, () => useFileRequests({
  timeline: () => props.items,
  epoch: () => 0,
  services: () => ({}),
  refresh: () => undefined,
  reread: () => undefined,
}), true)
function fileRequestGroups(activity: FileRequestActivity): FileRequestGroup[] {
  const group = fileRequests.groupOf(activity)
  return group ? [group] : []
}

// A (v0.1 activitySignature): a card or status line can also change in place — the commands of
// a run counting up, one of them waiting for approval, the run line naming its AI, a result line replacing it. That
// follows the tail under the same rule: only for a reader already at the bottom, never while older turns load.
function activitySignature(): string {
  return props.items
    .map((item) => {
      if (item.kind === 'commands') {
        const v = commandGroupView(item.activity, props.activeRunId ?? null)
        return `${item.key}|${v.phase}|${v.total}|${v.finished}|${v.failed}|${v.rejected}|${v.pending?.id ?? ''}`
      }
      if (item.kind === 'status') {
        const a = item.activity
        return `${item.key}|${a.code ?? ''}|${a.text ?? ''}|${a.run?.providerName ?? ''}|${a.run?.access ?? ''}`
      }
      if (item.kind === 'change') return `${item.key}|${item.activity.files.length}`
      if (item.kind === 'attachments' || item.kind === 'evidence_deletes') return `${item.key}|${fileRequests.groupOf(item.activity)?.signature ?? ''}`
      if (item.kind === 'case_self_check') return `${item.key}|${item.activity.status}`
      return ''
    })
    .join('\n')
}

watch(activitySignature, () => {
  if (pinned && !prepending && !props.loadingOlder) scrollToBottom()
})

// the newest message can also grow in place (its body replaced by a longer one, a table or code
// fence completed). That follows the tail under the same rule: only for a reader already at the bottom.
watch(
  () => {
    const last = props.items[props.items.length - 1]
    return last?.kind === 'message' ? last.turn.body.length : -1
  },
  () => {
    if (pinned) scrollToBottom()
  },
)

watch(
  () => props.chatId,
  () => {
    pinned = true
    scrollToBottom()
  },
)

watch(
  () => props.status,
  (status) => {
    if (status === 'ready') {
      pinned = true
      scrollToBottom()
      scheduleRead()
    }
  },
)

onMounted(() => {
  scrollToBottom()
  const el = scrollEl.value
  if (el && typeof ResizeObserver !== 'undefined') {
    observedSize = sizeOf(el)
    resizeObserver = new ResizeObserver(onResize)
    resizeObserver.observe(el)
  }
})

onBeforeUnmount(() => {
  if (viewedTimer !== null) clearTimeout(viewedTimer)
  resizeObserver?.disconnect()
  resizeObserver = null
})

defineExpose({ scrollToBottom })
</script>

<style scoped>
.conv-log {
  min-height: 0;
  flex: 1;
  overflow: auto;
  padding: 10px 9px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

/* conv-log is a column flex container with overflow:auto; keep every
   direct child (message, card, boundary, state) at its content height so the log scrolls
   instead of squeezing overflow:hidden cards. */
.conv-log > * {
  flex-shrink: 0;
}

.conv-log-state {
  margin: 0;
  padding: 24px 8px;
  text-align: center;
  color: var(--fg2-muted);
  font-size: 11px;
}

.conv-log-state--error {
  color: var(--fg2-status-danger-fg);
}

.conv-log-retry {
  margin-left: 6px;
  border: 0;
  background: transparent;
  color: var(--fg2-status-info-fg);
  font: inherit;
  text-decoration: underline;
  cursor: pointer;
}

.conv-older {
  align-self: center;
  height: 25px;
  padding: 0 10px;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius-pill);
  background: var(--fg2-control-surface-flat);
  color: var(--fg2-muted);
  font: inherit;
  font-size: var(--fg2-theme-fs-xs, 10.5px);
  cursor: pointer;
}

.conv-older:disabled {
  cursor: progress;
  opacity: var(--fg2-control-disabled-opacity);
}

.conv-boundary {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--fg2-status-info-fg);
  font-size: var(--fg2-theme-fs-xs, 10px);
}

.conv-checkpoint {
  color: var(--fg2-status-info-fg);
  font-weight: 600;
}
.is-unsent {
  opacity: 0.45;
}
.is-unsent:hover,
.is-unsent:focus-within {
  opacity: 0.8;
}
.conv-checkpoint-clear {
  padding: 0 6px;
  border: 1px solid var(--fg2-status-info-border);
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: inherit;
  font: inherit;
  cursor: pointer;
}
.conv-checkpoint-clear:disabled {
  cursor: default;
  opacity: 0.5;
}
.conv-boundary::before,
.conv-boundary::after {
  content: '';
  flex: 1;
  border-top: 1px var(--fg2-theme-solid, dashed) var(--fg2-status-info-border);
}
</style>
