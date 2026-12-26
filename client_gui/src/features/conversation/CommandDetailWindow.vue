<template>
  <ModelessShell
    ref="shell"
    kind="terminal"
    kind-color="#ffae57"
    :open="!closed"
    :title="title"
    :initial-x="140"
    :initial-y="150"
    :initial-width="640"
    :initial-height="460"
    :min-width="340"
    :min-height="200"
    v-model:minimized="minimized"
    @close="close"
  >
    <template v-if="copyText" #actions>
      <IconButton
        class="cdw-copy"
        :class="`is-${copyState}`"
        size="sm"
        :label="copyLabel"
        :title="copyLabel"
        data-test="tl-command-copy"
        :data-state="copyState"
        @mousedown.stop
        @click="copy"
      ><span aria-hidden="true">{{ copyIcon }}</span></IconButton>
    </template>
    <section ref="rootEl" class="cdw" data-test="tl-command-detail" :data-command-id="command.id" :data-state="command.state" role="dialog" :aria-label="title">
      <span v-if="copyState !== 'idle'" class="cdw-sr" role="status">{{ copyLabel }}</span>
      <template v-for="part in parts" :key="part">
        <dl v-if="part === 'meta'" class="cdw-meta" data-test="tl-command-detail-meta">
          <dt>{{ t('gui.conversation.command.detail.command') }}</dt>
          <dd><pre class="cdw-pre" data-test="tl-command-detail-command">{{ command.command }}</pre></dd>
          <template v-if="command.cwd">
            <dt>{{ t('gui.conversation.command.detail.cwd') }}</dt>
            <dd class="cdw-mono" data-test="tl-command-detail-cwd">{{ command.cwd }}</dd>
          </template>
          <dt>{{ t('gui.conversation.command.detail.state') }}</dt>
          <dd data-test="tl-command-detail-state">{{ stateText }}</dd>
          <dt>{{ t('gui.conversation.command.detail.exit_code') }}</dt>
          <dd class="cdw-mono" data-test="tl-command-detail-exit">{{ command.exitCode ?? t('gui.conversation.command.detail.none') }}</dd>
          <template v-if="command.durationMs != null">
            <dt>{{ t('gui.conversation.command.detail.duration') }}</dt>
            <dd data-test="tl-command-detail-duration">{{ formatCommandDuration(command.durationMs) }}</dd>
          </template>
        </dl>
        <section v-else-if="part === 'error'">
          <div class="cdw-head">{{ t('gui.conversation.command.detail.error') }}</div>
          <div class="cdw-error" data-test="tl-command-detail-error">
            <div v-for="line in errorLines" :key="line">{{ line }}</div>
          </div>
        </section>
        <p v-else-if="part === 'notice'" class="cdw-note" data-test="tl-command-detail-no-output">{{ outputNotice }}</p>
        <section v-else :data-test="`tl-command-detail-${part}`">
          <div class="cdw-head cdw-mono">
            <span>{{ part }}</span>
            <span v-if="part === 'stdout' ? command.stdoutTruncated : command.stderrTruncated" class="cdw-cut" :data-test="`tl-command-detail-${part}-truncated`">
              {{ t('gui.conversation.command.detail.truncated') }}
            </span>
          </div>
          <pre v-if="command[part]" class="cdw-pre">{{ command[part] }}</pre>
          <p v-else class="cdw-note">{{ t('gui.conversation.command.detail.empty') }}</p>
        </section>
      </template>
    </section>
  </ModelessShell>
</template>

<script setup lang="ts">
// Everything the server keeps about one command. Opened from the error button, the error and stderr come first.
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import IconButton from '../../components/ui/IconButton.vue'
import ModelessShell from '../../components/ui/ModelessShell.vue'
import { formatCommandDuration, isStoppedCommand } from './commandGroup'
import type { CommandRequestActivity } from './types'
import { useCopyFeedback } from './useCopyFeedback'

const props = defineProps<{
  command: CommandRequestActivity
  /** The command's number in the list, '?' while it is unknown. */
  number: number | '?'
  errorFirst: boolean
  /** Changes with every press of a list button. */
  requestVersion: number
}>()

const emit = defineEmits<{ close: [] }>()

const { t, te } = useI18n()
const shell = ref<InstanceType<typeof ModelessShell> | null>(null)
const rootEl = ref<HTMLElement | null>(null)
const minimized = ref(false)
const closed = ref(false)

const stateText = computed(() => t(`gui.conversation.command.state.${props.command.state}`))
const title = computed(() => t('gui.conversation.command.detail.title', { n: props.number, state: stateText.value }))

/** Every reason the server gave for the outcome, the raw code next to its wording. */
const errorLines = computed(() => {
  const c = props.command
  const lines: string[] = []
  if (c.state === 'rejected' && c.rejectedBy) lines.push(t(`gui.conversation.command.rejected_by.${c.rejectedBy}`))
  if (c.timedOut || c.state === 'timed_out') lines.push(t('gui.conversation.command.detail.timed_out'))
  if (c.errorCode) {
    const key = `gui.conversation.command.reason.${c.errorCode}`
    lines.push(te(key) ? `${t(key)} (${c.errorCode})` : c.errorCode)
  }
  if (!lines.length && c.state === 'failed' && c.exitCode != null) lines.push(t('gui.conversation.command.exit_code', { code: c.exitCode }))
  if (c.detail) lines.push(c.detail)
  return lines
})

/** A command that never started has no output, which is not the same as an empty output. */
const outputNotice = computed(() => {
  const c = props.command
  if (c.state === 'running') return t('gui.conversation.command.detail.running')
  if (c.startedAt) return ''
  if (c.state === 'pending_approval' || c.state === 'approving' || c.state === 'rejecting' || c.state === 'approved') {
    return t('gui.conversation.command.detail.not_started')
  }
  // A failure before the start can still have stored its message on stderr.
  return c.stdout || c.stderr ? '' : t('gui.conversation.command.detail.not_run')
})

type Part = 'meta' | 'error' | 'notice' | 'stdout' | 'stderr'
const parts = computed<Part[]>(() => {
  const order: Part[] = props.errorFirst ? ['error', 'stderr', 'meta', 'stdout', 'notice'] : ['meta', 'error', 'stdout', 'stderr', 'notice']
  return order.filter((part) => {
    if (part === 'error') return errorLines.value.length > 0
    if (part === 'notice') return outputNotice.value !== ''
    return part === 'meta' || outputNotice.value === ''
  })
})

/** The whole failure text, or '' for a command that is no failure. */
const copyText = computed(() => {
  const c = props.command
  if (!isStoppedCommand(c) && !c.errorCode && !c.timedOut && !c.exitCode) return ''
  const lines = [`${t('gui.conversation.command.title')}: ${stateText.value}`, ...errorLines.value]
  lines.push(`${t('gui.conversation.command.detail.command')}: ${c.command}`)
  if (c.cwd) lines.push(`${t('gui.conversation.command.detail.cwd')}: ${c.cwd}`)
  if (c.exitCode != null) lines.push(`${t('gui.conversation.command.detail.exit_code')}: ${c.exitCode}`)
  if (c.stderr) lines.push(`stderr:\n${c.stderr}`)
  if (c.stdout) lines.push(`stdout:\n${c.stdout}`)
  return lines.join('\n')
})
const { copyState, copyLabel, copyIcon, copy } = useCopyFeedback(() => copyText.value, () => rootEl.value)

watch(
  () => props.requestVersion,
  async () => {
    minimized.value = false
    await nextTick()
    if (closed.value) return
    rootEl.value?.scrollTo?.({ top: 0 })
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
.cdw {
  height: 100%;
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  color: var(--fg2-text);
  font-family: var(--fg2-font);
  font-size: 11px;
}

.cdw > * {
  flex-shrink: 0;
}

.cdw-meta {
  margin: 0;
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  align-items: baseline;
  gap: 4px 8px;
}

.cdw-meta dt {
  color: var(--fg2-muted);
  font-weight: 600;
}

.cdw-meta dd {
  min-width: 0;
  margin: 0;
  overflow-wrap: anywhere;
}

.cdw-mono,
.cdw-pre {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: var(--fg2-theme-fs-xs, 10.5px);
}

.cdw-pre {
  margin: 0;
  padding: 5px 6px;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-bg);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.cdw-head {
  margin-bottom: 3px;
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--fg2-muted);
  font-weight: 700;
}

.cdw-error {
  padding: 5px 6px;
  border: 1px solid var(--fg2-status-danger-border);
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-status-danger-bg);
  color: var(--fg2-status-danger-fg);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.cdw-cut {
  color: var(--fg2-status-warning-fg);
  font-weight: 600;
}

.cdw-note {
  margin: 0;
  color: var(--fg2-muted);
  font-style: italic;
}

.cdw-copy.is-done {
  color: var(--fg2-status-success-fg);
}

.cdw-copy.is-failed {
  color: var(--fg2-status-danger-fg);
}

.cdw-sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}

html[data-device]:not([data-device='desktop']) .cdw-copy {
  position: relative;
}

/* 44×44, on the left side so it stays clear of the window's own buttons. */
html[data-device]:not([data-device='desktop']) .cdw-copy::after {
  content: '';
  position: absolute;
  inset: -9px -3px -9px -15px;
}
</style>
