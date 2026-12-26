<template>
  <ModelessShell
    ref="shell"
    kind="terminal"
    kind-color="#ffae57"
    :open="!closed"
    :title="title"
    :initial-x="96"
    :initial-y="96"
    :initial-width="640"
    :initial-height="420"
    :min-width="340"
    :min-height="200"
    v-model:minimized="minimized"
    @close="close"
  >
    <section class="clw" data-test="clw" :data-group="groupId" role="dialog" :aria-label="title">
      <div class="clw-tools">
        <div class="clw-filter" role="group" :aria-label="t('gui.conversation.command.list.filter')">
          <button type="button" class="clw-btn" data-test="clw-filter-all" :aria-pressed="!failedOnly" @click="failedOnly = false">
            {{ t('gui.conversation.command.list.all', { n: total }) }}
          </button>
          <button type="button" class="clw-btn" data-test="clw-filter-failed" :aria-pressed="failedOnly" @click="failedOnly = true">
            {{ t('gui.conversation.command.failed', { n: failed }) }}
          </button>
        </div>
        <button v-if="loadFailed" type="button" class="clw-btn clw-btn--retry" data-test="clw-retry" @click="emit('retry')">
          {{ t('gui.conversation.retry') }}
        </button>
      </div>
      <ol ref="listEl" class="clw-list" data-test="clw-list" @scroll.passive="onScroll">
        <li
          v-for="row in shownRows"
          :key="row.command.id"
          class="clw-row"
          :class="{ 'is-selected': row.command.id === selectedId }"
          data-test="clw-row"
          :data-command-id="row.command.id"
          :data-state="row.command.state"
          :aria-current="row.command.id === selectedId ? 'true' : undefined"
        >
          <span class="clw-number" data-test="clw-number">{{ row.number }}</span>
          <span class="clw-state" data-test="clw-state">{{ t(`gui.conversation.command.state.${row.command.state}`) }}</span>
          <span class="clw-command" data-test="clw-command" :title="row.command.command">{{ row.command.command }}</span>
          <span class="clw-duration" data-test="clw-duration">{{ row.command.durationMs == null ? '' : formatCommandDuration(row.command.durationMs) }}</span>
          <span class="clw-actions">
            <CommandIconButton
              v-if="isStoppedCommand(row.command)"
              icon="error"
              :label="t('gui.conversation.command.list.open_error', { n: row.number })"
              data-test="clw-error"
              @click="emit('open-detail', { ...row, errorFirst: true })"
            />
            <CommandIconButton
              icon="document"
              :label="t('gui.conversation.command.list.open_detail', { n: row.number })"
              data-test="clw-detail"
              @click="emit('open-detail', { ...row, errorFirst: false })"
            />
          </span>
        </li>
      </ol>
    </section>
  </ModelessShell>
</template>

<script setup lang="ts">
// The commands of one AI run in the order they ran.
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ModelessShell from '../../components/ui/ModelessShell.vue'
import CommandIconButton from './CommandIconButton.vue'
import { formatCommandDuration, isFailedCommand, isStoppedCommand, type CommandRow } from './commandGroup'
import type { CommandDetailRequest } from './useCommandWindows'

const props = defineProps<{
  groupId: string
  rows: readonly CommandRow[]
  /** Every command of the run, also the ones `rows` still misses. */
  total: number
  failed: number
  /** Commands `rows` misses could not be read. */
  loadFailed: boolean
  /** Changes with every press of a line's button. */
  requestVersion: number
  /** The command the detail window shows. */
  selectedId: string | null
}>()

const emit = defineEmits<{ close: []; retry: []; 'open-detail': [request: CommandDetailRequest] }>()

const { t } = useI18n()
const shell = ref<InstanceType<typeof ModelessShell> | null>(null)
const minimized = ref(false)
const closed = ref(false)

const title = computed(() => t('gui.conversation.command.list.title', { n: props.total }))

const failedOnly = ref(false)
const shownRows = computed(() => (failedOnly.value ? props.rows.filter((row) => isFailedCommand(row.command)) : props.rows))

// The newest command is shown on opening and followed only while the reader stays at the end.
const END_SLACK_PX = 24
const listEl = ref<HTMLElement | null>(null)
let atEnd = true
function onScroll(): void {
  const el = listEl.value
  if (el && !minimized.value) atEnd = el.scrollHeight - el.scrollTop - el.clientHeight < END_SLACK_PX
}
function followEnd(): void {
  const el = listEl.value
  if (el && atEnd) el.scrollTop = el.scrollHeight
}
watch([shownRows, minimized], followEnd, { flush: 'post' })
watch(failedOnly, () => { atEnd = true })

watch(
  [() => props.groupId, () => props.requestVersion],
  async ([id], [before]) => {
    if (id !== before) failedOnly.value = false
    minimized.value = false
    atEnd = true
    await nextTick()
    if (closed.value) return
    followEnd()
    shell.value?.bringToFront()
  },
  { immediate: true },
)

function close(): void {
  closed.value = true
  emit('close')
}
onBeforeUnmount(() => {
  closed.value = true
})
</script>

<style scoped>
.clw {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  color: var(--fg2-text);
  font-family: var(--fg2-font);
  font-size: 11px;
}

.clw-tools {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.clw-filter {
  display: flex;
  gap: 4px;
}

.clw-btn {
  height: 24px;
  padding: 0 9px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: inherit;
  font: inherit;
  cursor: pointer;
}

.clw-btn[aria-pressed='true'] {
  border-color: var(--fg2-status-info-border);
  background: var(--fg2-selected, var(--fg2-status-info-bg));
  color: var(--fg2-status-info-fg);
}

.clw-btn--retry {
  border-color: var(--fg2-status-danger-border);
  color: var(--fg2-status-danger-fg);
}

.clw-btn:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

.clw-list {
  flex: 1;
  min-height: 0;
  margin: 0;
  padding: 0;
  overflow: auto;
  list-style: none;
}

.clw-row {
  min-height: 36px;
  padding: 3px 4px;
  display: grid;
  grid-template-columns: minmax(24px, max-content) 62px minmax(0, 1fr) max-content 61px;
  align-items: center;
  gap: 8px;
  border-bottom: 1px solid var(--fg2-line);
}

.clw-row.is-selected {
  background: var(--fg2-selected, var(--fg2-status-info-bg));
}

.clw-number,
.clw-duration {
  color: var(--fg2-muted);
  text-align: right;
}

.clw-state {
  color: var(--fg2-status-warning-fg);
  font-weight: 600;
}

.clw-row[data-state='succeeded'] .clw-state {
  color: var(--fg2-status-success-fg);
}

.clw-row[data-state='running'] .clw-state {
  color: var(--fg2-status-info-fg);
}

.clw-row[data-state='failed'] .clw-state,
.clw-row[data-state='timed_out'] .clw-state,
.clw-row[data-state='rejected'] .clw-state {
  color: var(--fg2-status-danger-fg);
}

.clw-row[data-state='cancelled'] .clw-state {
  color: var(--fg2-muted);
}

.clw-command {
  overflow: hidden;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.clw-actions {
  display: flex;
  justify-content: flex-end;
  gap: 5px;
}

html[data-device]:not([data-device='desktop']) .clw-tools {
  min-height: 44px;
}

html[data-device]:not([data-device='desktop']) .clw-btn {
  position: relative;
  min-width: 42px;
}

html[data-device]:not([data-device='desktop']) .clw-btn::after {
  content: '';
  position: absolute;
  inset: -11px -2px; /* 1px border: at least 44×44 */
}

/* Rows of 45px and buttons 16px apart keep the 44px areas from overlapping; 8px on the right keeps the list from cutting them. */
html[data-device]:not([data-device='desktop']) .clw-row {
  min-height: 45px;
  padding-right: 8px;
  grid-template-columns: minmax(20px, max-content) 54px minmax(0, 1fr) max-content 72px;
}

html[data-device]:not([data-device='desktop']) .clw-actions {
  gap: 16px;
}
</style>
