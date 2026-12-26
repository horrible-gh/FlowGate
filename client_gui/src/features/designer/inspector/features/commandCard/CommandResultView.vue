<template>
  <!-- One command of a run, the body of the card's `result` window: ◂ ▸ go to the command before and after it, then its
       facts, the whole command line and the end of its output. The two boxes scroll on their own and each has [Copy].
       An output longer than the server keeps says so. -->
  <div class="command-result" data-test="command-window-detail" :data-status="result.status">
    <div class="command-result-bar">
      <Button size="sm" variant="secondary" :disabled="result.index <= 1" :aria-label="t(k('result_previous'))" data-test="command-result-previous" @click="emit('show', result.index - 1)">◂</Button>
      <span data-test="command-result-position">{{ result.index }} / {{ total }}</span>
      <Button size="sm" variant="secondary" :disabled="result.index >= total" :aria-label="t(k('result_next'))" data-test="command-result-next" @click="emit('show', result.index + 1)">▸</Button>
      <span class="command-result-spacer" />
      <span class="command-result-muted">{{ commandClockSpan(result.startedAt, result.finishedAt) }}</span>
      <span class="command-result-state" :data-tone="view.tone" data-test="command-result-state">{{ t(`gui.inspector.commandCard.${view.key}`) }}</span>
    </div>
    <dl class="command-result-facts" data-test="command-result-facts">
      <div><dt>{{ t(k('field_cwd')) }}</dt><dd>{{ result.cwd === '.' ? t(k('field_cwd_placeholder')) : result.cwd }}</dd></div>
      <div><dt>{{ t(k('col_code')) }}</dt><dd>{{ result.exitCode ?? '—' }}</dd></div>
      <div><dt>{{ t(k('col_time')) }}</dt><dd>{{ secondsText(commandSeconds(result.durationMs)) }}</dd></div>
      <div><dt>{{ t(k('field_on_failure')) }}</dt><dd>{{ t(k(result.onFailure === 'continue' ? 'chip_continue' : 'chip_stop')) }}</dd></div>
      <div><dt>{{ t(k('limit')) }}</dt><dd>{{ secondsText(result.timeoutSeconds) }}</dd></div>
    </dl>
    <section class="command-result-part command-result-part--command">
      <div class="command-result-head">
        <span>{{ t(k('field_command')) }}</span>
        <span class="command-result-spacer" />
        <CopyButton v-bind="copyWords" :text="result.command" :name="t(k('copy_command'))" data-test="command-result-copy-command" />
      </div>
      <div :key="`command:${runId}:${result.index}`" class="command-result-box" tabindex="0">
        <pre data-test="command-result-command"><span v-for="(word, at) in commandWords(result.command)" :key="at">{{ word }}</span></pre>
      </div>
    </section>
    <section class="command-result-part command-result-part--output">
      <div class="command-result-head">
        <span>{{ t(k('output')) }}</span>
        <span v-if="result.outputTruncated" class="command-result-cut" data-test="command-result-cut">{{ t(k('output_cut'), { n: OUTPUT_MAX_LENGTH.toLocaleString() }) }}</span>
        <span class="command-result-spacer" />
        <CopyButton v-bind="copyWords" :text="result.outputTail" :name="t(k('copy_output'))" data-test="command-result-copy-output" />
      </div>
      <div :key="`output:${runId}:${result.index}`" class="command-result-box" tabindex="0">
        <pre :class="{ 'command-result-muted': !result.outputTail }" data-test="command-result-output">{{ outputText }}</pre>
      </div>
    </section>
    <div class="command-result-foot">
      <Button size="sm" variant="secondary" data-test="command-window-close" @click="emit('close')">{{ t(k('close')) }}</Button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../../../../components/ui/Button.vue'
import CopyButton from '../../../../../components/ui/CopyButton.vue'
import {
  OUTPUT_MAX_LENGTH,
  commandClockSpan,
  commandOutputNote,
  commandResultView,
  commandSeconds,
  commandWords,
  type ResultFacts,
} from './commandCardModel'

const props = defineProps<{
  runId: string
  result: ResultFacts
  /** How many commands the run has. */
  total: number
}>()

const emit = defineEmits<{ show: [index: number]; close: [] }>()

const { t } = useI18n()
const k = (key: string) => `gui.inspector.commandCard.window.${key}`

const view = computed(() => commandResultView(props.result.status))
const copyWords = computed(() => ({ label: t(k('copy')), doneLabel: t(k('copied')), failedLabel: t(k('copy_failed')) }))
const outputText = computed(() => {
  const note = commandOutputNote(props.result.outputTail)
  if (note) return t(`gui.inspector.commandCard.${note.key}`, note.params)
  return props.result.outputTail || t(k('output_none'))
})
const secondsText = (seconds: number | null) => (seconds === null ? '—' : t(k('seconds'), { n: seconds }))
</script>

<style scoped>
.command-result {
  display: flex;
  flex-direction: column;
  gap: 10px;
  height: 100%;
  min-height: 0;
  font-size: 12px;
}

.command-result-bar,
.command-result-head {
  display: flex;
  flex: none;
  align-items: center;
  gap: 8px;
}

.command-result-spacer { flex: 1; }
.command-result-muted { color: var(--fg2-muted); }

.command-result-state {
  color: var(--fg2-muted);
  font-weight: 700;
}

.command-result-state[data-tone="info"] { color: var(--fg2-status-info-fg); }
.command-result-state[data-tone="success"] { color: var(--fg2-status-success-fg); }
.command-result-state[data-tone="danger"] { color: var(--fg2-status-danger-fg); }

.command-result-facts {
  display: flex;
  flex: none;
  flex-wrap: wrap;
  gap: 4px 20px;
  margin: 0;
}

.command-result-facts > div {
  display: flex;
  gap: 8px;
  min-width: 0;
}

.command-result-facts dt {
  flex: none;
  color: var(--fg2-muted);
}

.command-result-facts dd {
  min-width: 0;
  margin: 0;
  overflow-wrap: anywhere;
}

.command-result-part {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-height: 0;
}

.command-result-part--command {
  flex: 0 0 auto;
  max-height: 45%;
}

.command-result-part--output {
  flex: 1 1 0;
  min-height: 110px;
}

.command-result-head {
  color: var(--fg2-muted);
  font-weight: 700;
}

.command-result-cut {
  padding: 1px 8px;
  border: 1px solid var(--fg2-status-warning-border);
  border-radius: var(--fg2-control-radius-pill);
  color: var(--fg2-status-warning-fg);
  font-size: 11px;
  font-weight: 600;
}

.command-result-box {
  flex: 1 1 auto;
  min-height: 0;
  padding: 8px 10px;
  border: 1px solid var(--fg2-line);
  border-radius: 8px;
  background: color-mix(in srgb, var(--fg2-text) 4%, transparent);
  overflow: auto;
}

.command-result-box:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

.command-result-box pre {
  margin: 0;
  font-family: ui-monospace, Consolas, monospace;
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  line-height: 1.5;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

/* An argument moves to the next line whole; only one longer than the line is broken. */
.command-result-part--command pre > span {
  display: inline-block;
  max-width: 100%;
}

.command-result-foot {
  display: flex;
  flex: none;
  justify-content: flex-end;
  padding-top: 10px;
  border-top: 1px solid var(--fg2-line);
}
</style>
