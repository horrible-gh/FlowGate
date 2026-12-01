<template>
  <!-- The command card's documents tab: where a document card lists its documents, two lines of the same kind —
       커맨드 (how many commands the card holds) and 실행 기록 (how its last run ended). The lines only summarize: a
       command is added or edited, and a run record read, in the detail window a line opens. ✎ and ▶ are drawn only
       for a person who may change the Flow, also while a Graph run waits on the card. Every other card draws nothing. -->
  <section v-if="card" class="inspector-command-card" data-test="command-card" :data-node="card.nodeKey" :data-status="state?.status">
    <InspectorSlotRow
      kind="result"
      :name="t(k('commands.label'))"
      :openable="true"
      :empty="count === 0"
      :empty-text="t(k('commands.empty'))"
      :summary="commandsText"
      :summary-title="first ?? undefined"
      :test-ids="{ summary: 'command-card-commands-summary' }"
      data-test="command-card-commands"
      @open="openCommands"
    >
      <IconButton
        v-if="canChange"
        :label="t(k('commands.edit'))"
        :title="t(k('commands.edit'))"
        variant="secondary"
        size="sm"
        data-test="command-card-edit"
        @click="openCommands"
      >✎</IconButton>
      <IconButton
        v-if="canChange"
        :label="t(k('commands.run'))"
        :title="runTitle"
        variant="secondary"
        size="sm"
        :disabled="running || count === 0"
        data-test="command-card-run"
        @click="run"
      >
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round" aria-hidden="true" focusable="false">
          <path d="M5 3.5l7 4.5-7 4.5z" />
        </svg>
      </IconButton>
    </InspectorSlotRow>
    <InspectorSlotRow
      kind="result"
      :name="t(k('runs.label'))"
      :openable="true"
      :empty="!lastRun"
      :empty-text="t(k('runs.empty'))"
      :state="runState"
      :summary="runText"
      :danger="runState?.tone === 'danger'"
      :test-ids="{ state: 'command-card-run-state', summary: 'command-card-run-summary' }"
      data-test="command-card-runs"
      @open="openRuns"
    >
      <InspectorOpenButton :title="t(k('runs.open'))" data-test="command-card-runs-open" @click="openRuns" />
    </InspectorSlotRow>
    <p v-if="failureText" class="inspector-command-card-note" data-test="command-card-failure">{{ failureText }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import IconButton from '../../../../../components/ui/IconButton.vue'
import InspectorOpenButton from '../../parts/InspectorOpenButton.vue'
import InspectorSlotRow from '../../parts/InspectorSlotRow.vue'
import type { InspectorTarget } from '../../inspectorTarget'
import { commandCardViewLocked, commandClock, commandRunLine, commandSpanSeconds, commandsSummary, type CommandCardFailure } from './commandCardModel'
import { commandCardLoadRuns, commandCardStart, useCommandCard } from './useCommandCard'
import { openCommandCardWindow } from './useCommandCardWindows'

const props = defineProps<{
  target: InspectorTarget
}>()

const { t } = useI18n()
const k = (key: string) => `gui.inspector.commandCard.${key}`

const { card, state } = useCommandCard(() => props.target)
const startFailure = ref<CommandCardFailure | null>(null)

// Until the card's own read answers, the lines show what the Canvas read of it.
const count = computed(() => state.value?.data?.commands.length ?? props.target.commands?.count ?? 0)
const first = computed(() => state.value?.data?.commands[0]?.command ?? props.target.commands?.first ?? null)
const lastRun = computed(() => state.value?.data?.lastRun ?? props.target.commands?.lastRun ?? null)
const running = computed(() => state.value?.data?.running === true || state.value?.starting === true || lastRun.value?.status === 'running')
// A card a Graph run stopped at stays changeable while the run waits (commandCardViewLocked).
const canChange = computed(() => !commandCardViewLocked(props.target) && state.value?.data?.editable === true)

const commandsText = computed(() => {
  const line = commandsSummary(count.value, first.value)
  return line ? t(k(line.key), line.params) : null
})

const runState = computed(() => {
  if (!lastRun.value) return null
  const line = commandRunLine(lastRun.value)
  return { label: t(k(line.key), line.params), tone: line.tone }
})

const runText = computed(() => {
  const run = lastRun.value
  if (!run) return null
  const time = commandClock(run.startedAt, false)
  const seconds = commandSpanSeconds(run.startedAt, run.finishedAt)
  return seconds === null
    ? t(k('runs.summary'), { no: run.runNo, time })
    : t(k('runs.summary_took'), { no: run.runNo, time, seconds })
})

const runTitle = computed(() => (running.value ? t(k('commands.run_busy')) : count.value === 0 ? t(k('commands.run_empty')) : t(k('commands.run'))))

const failureText = computed(() => {
  const failure = startFailure.value ?? (state.value?.status === 'error' ? state.value.failure : null)
  if (!failure) return ''
  const words = t(k(`failure.${failure.key}`))
  return failure.message ? `${words} — ${failure.message}` : words
})

function openCommands(): void {
  if (card.value) openCommandCardWindow(card.value, 'commands')
}

function openRuns(): void {
  if (!card.value) return
  openCommandCardWindow(card.value, 'runs')
  void commandCardLoadRuns(card.value)
}

async function run(): Promise<void> {
  if (!card.value || running.value) return
  startFailure.value = null
  const answer = await commandCardStart(card.value)
  if (!answer.ok) startFailure.value = answer.failure
}
</script>

<style scoped>
.inspector-command-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.inspector-command-card-note {
  margin: 0;
  color: var(--fg2-status-danger-fg);
  font-size: 12px;
}
</style>
