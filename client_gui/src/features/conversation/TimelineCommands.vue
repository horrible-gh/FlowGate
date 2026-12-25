<template>
  <!-- The commands of one AI run as one line, and the command waiting for approval under it. -->
  <div class="tlc" :class="`tlc--${view.phase}`" data-test="tl-commands" :data-state="view.phase">
    <div class="tlc-line">
      <span class="tlc-icon" data-test="tl-commands-icon" aria-hidden="true">⌘</span>
      <span class="tlc-text" data-test="tl-commands-text">{{ text }}</span>
      <span v-if="view.failed" class="tlc-badge tlc-badge--failed" data-test="tl-commands-failed">
        {{ t('gui.conversation.command.failed', { n: view.failed }) }}
      </span>
      <span v-if="view.rejected" class="tlc-badge" data-test="tl-commands-rejected">
        {{ t('gui.conversation.command.rejected', { n: view.rejected }) }}
      </span>
      <CommandIconButton
        class="tlc-open"
        icon="document"
        :label="t('gui.conversation.command.list.open')"
        aria-haspopup="dialog"
        data-test="tl-commands-open"
        @click="emit('open-list')"
      />
    </div>
    <div v-if="view.pending" class="tlc-approval" data-test="tl-command-approval" :data-command-id="view.pending.id">
      <code class="tlc-command" data-test="tl-command-text">{{ view.pending.command }}</code>
      <div v-if="!view.pending.decisionForbidden" class="tlc-actions">
        <button type="button" class="tlc-btn tlc-btn--reject" data-test="tl-command-reject" :disabled="blocked" @click="decide('reject')">
          {{ t('gui.conversation.command.reject') }}
        </button>
        <button type="button" class="tlc-btn tlc-btn--approve" data-test="tl-command-approve" :disabled="blocked" @click="decide('approve')">
          {{ t('gui.conversation.command.approve') }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import CommandIconButton from './CommandIconButton.vue'
import { commandGroupView, type CommandGroup } from './commandGroup'
import type { CommandDecision } from './types'

const props = defineProps<{
  group: CommandGroup
  /** The run in progress in this chat, if any. */
  activeRunId: string | null
  /** Commands with a decision on its way. */
  deciding: readonly string[]
  readOnly?: boolean
}>()

const emit = defineEmits<{
  decide: [commandId: string, decision: CommandDecision]
  'open-list': []
}>()

const { t } = useI18n()

const view = computed(() => commandGroupView(props.group, props.activeRunId))
const text = computed(() => {
  const { phase, total, finished, rejected } = view.value
  if (phase === 'waiting') return t('gui.conversation.command.line.waiting', { n: finished })
  if (phase === 'running') return t('gui.conversation.command.line.running', { n: total })
  return t('gui.conversation.command.line.done', { n: total - rejected })
})

// The next command appears where the last one was decided, so a second click must not reach it.
const DECISION_LOCK_MS = 400
const locked = ref(false)
let lockTimer: ReturnType<typeof setTimeout> | null = null

function unlock(): void {
  if (lockTimer !== null) clearTimeout(lockTimer)
  lockTimer = null
  locked.value = false
}

watch(
  () => view.value.pending?.id,
  (id) => {
    unlock()
    if (!id) return
    locked.value = true
    lockTimer = setTimeout(unlock, DECISION_LOCK_MS)
  },
  { immediate: true },
)
onBeforeUnmount(unlock)

const blocked = computed(() => {
  const id = view.value.pending?.id
  return locked.value || !!props.readOnly || (!!id && props.deciding.includes(id))
})

function decide(decision: CommandDecision): void {
  const id = view.value.pending?.id
  if (id && !blocked.value) emit('decide', id, decision)
}
</script>

<style scoped>
.tlc {
  margin: 0 4px;
  border: 1px solid var(--fg2-status-warning-border);
  border-left: 4px solid var(--fg2-status-warning-fg);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-status-warning-bg);
  color: var(--fg2-text);
  font-size: 12px;
}

.tlc-line {
  min-height: 34px;
  padding: 2px 5px 2px 10px;
  display: flex;
  align-items: center;
  gap: 7px;
}

.tlc-icon {
  flex: none;
  width: 20px;
  height: 20px;
  display: grid;
  place-items: center;
  border: 1px solid var(--fg2-status-warning-fg);
  border-radius: var(--fg2-theme-r, 6px);
  color: var(--fg2-status-warning-fg);
  line-height: 1;
}

.tlc-text {
  min-width: 0;
  color: var(--fg2-status-warning-fg);
  font-weight: 700;
}

.tlc-badge {
  flex: none;
  padding: 0 6px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-theme-r, 6px);
  background: var(--fg2-bg);
  color: var(--fg2-text);
  font-size: 11px;
  font-weight: 600;
}

.tlc-badge--failed {
  border-color: var(--fg2-status-danger-border);
  color: var(--fg2-status-danger-fg);
}

.tlc-open {
  margin-left: auto;
}

.tlc--running .tlc-icon {
  background: var(--fg2-status-warning-fg);
  color: var(--fg2-bg);
  animation: tlc-blink 1.4s infinite ease-in-out;
}

@keyframes tlc-blink {
  50% { opacity: 0.4; }
}

@media (prefers-reduced-motion: reduce) {
  .tlc--running .tlc-icon { animation: none; }
}

.tlc--waiting {
  border-color: var(--fg2-status-warning-fg);
}

.tlc--waiting .tlc-line {
  background: var(--fg2-status-warning-fg);
}

.tlc--waiting .tlc-text {
  color: var(--fg2-bg);
}

.tlc--waiting .tlc-icon {
  border-color: var(--fg2-bg);
  background: var(--fg2-bg);
}

.tlc--waiting .tlc-open {
  background: var(--fg2-bg);
}

.tlc-approval {
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.tlc-command {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 11px;
  line-height: 1.5;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.tlc-actions {
  align-self: flex-end;
  display: flex;
  gap: 5px;
}

.tlc-btn {
  height: 24px;
  padding: 0 8px;
  border: 1px solid var(--fg2-status-success-border);
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-status-success-bg);
  color: var(--fg2-status-success-fg);
  font: inherit;
  font-size: var(--fg2-theme-fs-xs, 10.5px);
  cursor: pointer;
}

.tlc-btn--reject {
  border-color: var(--fg2-status-danger-border);
  background: var(--fg2-status-danger-bg);
  color: var(--fg2-status-danger-fg);
}

.tlc-btn:disabled {
  cursor: not-allowed;
  opacity: var(--fg2-control-disabled-opacity);
}

.tlc-btn:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

html[data-device]:not([data-device='desktop']) .tlc-btn {
  position: relative;
  height: 28px;
  min-width: 40px;
}

html[data-device]:not([data-device='desktop']) .tlc-btn::after {
  content: '';
  position: absolute;
  inset: -9px -3px; /* 1px border: at least 44×44 */
}
</style>
