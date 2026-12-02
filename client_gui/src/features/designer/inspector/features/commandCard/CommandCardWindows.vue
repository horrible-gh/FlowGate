<template>
  <!-- The command card's detail windows (useCommandCardWindows), drawn by the Frame's windows host whatever is selected.
       `commands`: the card's list is added to and edited here — the list at the left ([＋ 커맨드 추가], one line per
       command with what a failure does), the picked command's form at the right (커맨드 · 작업 폴더 · 시간 제한 ·
       실패하면, ↑ ↓ 삭제), [되돌리기] · [저장] · [닫기] below. Nothing is saved until [저장].
       `runs`: the run records — the run is picked at the top (the newest first), [다시 실행] starts a new run that is
       added as a new record; each command shows its result, exit code and time, and a click unfolds the end of its
       output. Esc does not close a window. -->
  <ModelessShell
    v-for="win in commandCardWindows"
    :key="win.id"
    kind-color="#15c9d4"
    kind="window"
    :open="true"
    :initial-x="win.x"
    :initial-y="win.y"
    :initial-width="win.kind === 'commands' ? 760 : 680"
    :initial-height="win.kind === 'commands' ? 520 : 460"
    :min-width="480"
    :min-height="320"
    :close-on-escape="false"
    @close="closeCommandCardWindow(win)"
  >
    <template #header>
      <span class="command-window-heading" data-test="command-window-title">
        <span class="command-window-title">{{ t(k(win.kind === 'commands' ? 'window.commands_title' : 'window.runs_title'), { card: win.card.short || win.card.title }) }}</span>
        <span v-if="win.card.short && win.card.title" class="command-window-sub">{{ win.card.title }}</span>
      </span>
    </template>

    <!-- commands -->
    <div v-if="win.kind === 'commands'" class="command-window" data-test="command-window-commands" :data-node="win.card.nodeKey">
      <p class="command-window-notice" data-test="command-window-notice">
        <strong>{{ t(k('window.notice_lead')) }}</strong> {{ t(k('window.notice')) }}
      </p>
      <p v-if="!ready(win)" class="command-window-note">{{ t(k('window.loading')) }}</p>
      <div v-else class="command-window-split">
        <div class="command-window-list" data-test="command-window-list">
          <button
            v-for="(draft, index) in win.drafts"
            :key="draft.id"
            type="button"
            class="command-window-item"
            :class="{ 'is-selected': draft.id === win.selected, 'is-invalid': win.checked && commandProblem(draft) !== null }"
            data-test="command-window-item"
            @click="win.selected = draft.id"
          >
            <span class="command-window-item-no">{{ index + 1 }}</span>
            <span class="command-window-item-text" :title="draft.command">{{ draft.command || '—' }}</span>
            <span class="command-window-chip" :data-on-failure="draft.onFailure">{{ t(k(draft.onFailure === 'continue' ? 'window.chip_continue' : 'window.chip_stop')) }}</span>
          </button>
          <p v-if="!win.drafts.length" class="command-window-note" data-test="command-window-none">{{ t(k('window.none')) }}</p>
          <Button
            size="sm"
            variant="secondary"
            class="command-window-add"
            :disabled="locked(win) || win.busy || win.drafts.length >= COMMANDS_MAX"
            :title="win.drafts.length >= COMMANDS_MAX ? t(k('problem.too_many')) : lockText(win)"
            data-test="command-window-add"
            @click="add(win)"
          >{{ t(k('window.add')) }}</Button>
        </div>
        <div class="command-window-form" data-test="command-window-form">
          <template v-if="picked(win)">
            <div class="command-window-form-head">
              <span class="command-window-form-title">{{ t(k('window.item'), { n: pickedIndex(win) + 1 }) }}</span>
              <Button size="sm" variant="secondary" :disabled="locked(win) || win.busy || pickedIndex(win) === 0" data-test="command-window-up" @click="move(win, -1)">↑ {{ t(k('window.up')) }}</Button>
              <Button size="sm" variant="secondary" :disabled="locked(win) || win.busy || pickedIndex(win) === win.drafts.length - 1" data-test="command-window-down" @click="move(win, 1)">↓ {{ t(k('window.down')) }}</Button>
              <Button size="sm" variant="secondary" class="command-window-remove" :disabled="locked(win) || win.busy" data-test="command-window-remove" @click="remove(win)">{{ t(k('window.remove')) }}</Button>
            </div>
            <label class="command-window-field">
              <span class="command-window-label">{{ t(k('window.field_command')) }}</span>
              <Input
                v-model="picked(win)!.command"
                class="command-window-mono"
                :invalid="shownProblem(win)?.startsWith('command_') === true"
                :disabled="locked(win) || win.busy"
                data-test="command-window-command"
              />
              <span class="command-window-hint">{{ t(k('window.field_command_hint')) }}</span>
            </label>
            <label class="command-window-field">
              <span class="command-window-label">{{ t(k('window.field_cwd')) }}</span>
              <Input
                v-model="picked(win)!.cwd"
                class="command-window-mono"
                :placeholder="t(k('window.field_cwd_placeholder'))"
                :invalid="shownProblem(win) === 'cwd_invalid'"
                :disabled="locked(win) || win.busy"
                data-test="command-window-cwd"
              />
              <span class="command-window-hint">{{ t(k('window.field_cwd_hint')) }}</span>
            </label>
            <div class="command-window-pair">
              <label class="command-window-field">
                <span class="command-window-label">{{ t(k('window.field_timeout')) }}</span>
                <Input
                  v-model="picked(win)!.timeout"
                  type="number"
                  :invalid="shownProblem(win) === 'timeout_range'"
                  :disabled="locked(win) || win.busy"
                  data-test="command-window-timeout"
                />
              </label>
              <label class="command-window-field command-window-field--grow">
                <span class="command-window-label">{{ t(k('window.field_on_failure')) }}</span>
                <Select
                  :model-value="picked(win)!.onFailure"
                  :options="onFailureOptions"
                  :disabled="locked(win) || win.busy"
                  data-test="command-window-on-failure"
                  @update:model-value="(value: string) => (picked(win)!.onFailure = value === 'continue' ? 'continue' : 'stop')"
                />
              </label>
            </div>
            <p v-if="shownProblem(win)" class="command-window-note is-danger" data-test="command-window-problem">{{ t(k(`problem.${shownProblem(win)}`)) }}</p>
          </template>
          <p v-else class="command-window-note">{{ t(k(win.drafts.length ? 'window.pick' : 'window.none')) }}</p>
        </div>
      </div>
      <p v-if="win.failure" class="command-window-note is-danger" data-test="command-window-failure" :data-key="win.failure.key">{{ failureText(win.failure) }}</p>
      <p v-else-if="lockText(win)" class="command-window-note" data-test="command-window-lock">{{ lockText(win) }}</p>
      <div class="command-window-bar">
        <Button size="sm" variant="secondary" :disabled="win.busy || !ready(win) || unchanged(win)" data-test="command-window-revert" @click="revert(win)">{{ t(k('window.revert')) }}</Button>
        <Button size="sm" variant="primary" :loading="win.busy" :disabled="locked(win) || !ready(win) || unchanged(win)" :title="lockText(win)" data-test="command-window-save" @click="save(win)">{{ t(k('window.save')) }}</Button>
        <Button size="sm" variant="secondary" data-test="command-window-close" @click="closeCommandCardWindow(win)">{{ t(k('window.close')) }}</Button>
      </div>
    </div>

    <!-- runs -->
    <div v-else class="command-window" data-test="command-window-runs" :data-node="win.card.nodeKey">
      <div class="command-window-run-bar">
        <Select
          v-if="runsOf(win).length"
          class="command-window-run-pick"
          :model-value="shownRun(win)?.commandRunId ?? ''"
          :options="runOptions(win)"
          data-test="command-window-run-pick"
          @update:model-value="(value: string) => pickRun(win, value)"
        />
        <span class="command-window-spacer" />
        <Button
          v-if="canRun(win)"
          size="sm"
          variant="secondary"
          :loading="stateOf(win).starting"
          :disabled="isRunning(win) || !hasCommands(win)"
          :title="isRunning(win) ? t(k('commands.run_busy')) : !hasCommands(win) ? t(k('commands.run_empty')) : undefined"
          data-test="command-window-rerun"
          @click="rerun(win)"
        >{{ t(k('window.rerun')) }}</Button>
      </div>
      <p v-if="stateOf(win).runsStatus === 'loading'" class="command-window-note">{{ t(k('window.loading')) }}</p>
      <p v-else-if="!shownRun(win)" class="command-window-note" data-test="command-window-runs-none">{{ t(k('window.runs_none')) }}</p>
      <template v-else>
        <div class="command-window-run-head" data-test="command-window-run-head">
          <strong>{{ t(k('window.run_head'), { no: shownRun(win)!.runNo }) }}</strong>
          <span class="command-window-sub">{{ runSpan(shownRun(win)!) }}</span>
          <span class="command-window-sub">{{ t(k(shownRun(win)!.trigger === 'flow' ? 'window.trigger_flow' : 'window.trigger_manual')) }}</span>
          <span class="command-window-spacer" />
          <span class="command-window-state" :data-tone="runLine(shownRun(win)!).tone" data-test="command-window-run-state">{{ t(k(runLine(shownRun(win)!).key), runLine(shownRun(win)!).params) }}</span>
        </div>
        <div class="command-window-table" role="table" data-test="command-window-results">
          <div class="command-window-row is-head" role="row">
            <span role="columnheader">{{ t(k('window.col_no')) }}</span>
            <span role="columnheader">{{ t(k('window.col_command')) }}</span>
            <span role="columnheader">{{ t(k('window.col_result')) }}</span>
            <span role="columnheader">{{ t(k('window.col_code')) }}</span>
            <span role="columnheader">{{ t(k('window.col_time')) }}</span>
          </div>
          <template v-for="result in shownRun(win)!.results" :key="result.index">
            <button type="button" class="command-window-row" role="row" :aria-expanded="unfolded(win, result)" data-test="command-window-result" :data-status="result.status" @click="toggle(win, result.index)">
              <span role="cell">{{ result.index }}</span>
              <span role="cell" class="command-window-mono command-window-cut" :title="result.command">{{ result.command }}</span>
              <span role="cell" class="command-window-state" :data-tone="commandResultView(result.status).tone">{{ t(k(commandResultView(result.status).key)) }}</span>
              <span role="cell">{{ result.exitCode ?? '—' }}</span>
              <span role="cell">{{ commandSeconds(result.durationMs) === null ? '—' : t(k('window.seconds'), { n: commandSeconds(result.durationMs)! }) }}</span>
            </button>
            <pre v-if="unfolded(win, result)" class="command-window-output" data-test="command-window-output">{{ outputText(result.outputTail) }}</pre>
          </template>
        </div>
        <p class="command-window-hint">{{ t(k('window.output_note')) }}</p>
      </template>
      <p v-if="win.failure" class="command-window-note is-danger" data-test="command-window-failure" :data-key="win.failure.key">{{ failureText(win.failure) }}</p>
      <div class="command-window-bar">
        <Button size="sm" variant="secondary" data-test="command-window-close" @click="closeCommandCardWindow(win)">{{ t(k('window.close')) }}</Button>
      </div>
    </div>
  </ModelessShell>
</template>

<script setup lang="ts">
// `target` is the selected card (null: none): a window of that card follows its read-only view.
import { computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../../../../components/ui/Button.vue'
import Input from '../../../../../components/ui/Input.vue'
import ModelessShell from '../../../../../components/ui/ModelessShell.vue'
import Select from '../../../../../components/ui/Select.vue'
import type { InspectorTarget } from '../../inspectorTarget'
import {
  COMMANDS_MAX,
  commandCardViewLocked,
  commandClock,
  commandDraftOf,
  commandDraftsUnchanged,
  commandFactsOf,
  commandOutputNote,
  commandProblem,
  commandResultView,
  commandRunLine,
  commandSeconds,
  commandSpanSeconds,
  commandsMoved,
  type CommandCardFailure,
  type CommandDraft,
  type CommandProblem,
  type RunFacts,
} from './commandCardModel'
import {
  commandCardLoad,
  commandCardLoadRuns,
  commandCardOf,
  commandCardSave,
  commandCardStart,
  commandCardState,
  sameCommandCard,
  type CommandCardState,
} from './useCommandCard'
import { closeCommandCardWindow, commandCardWindows, resetCommandCardWindow, type CommandCardWindow } from './useCommandCardWindows'

const props = defineProps<{
  target: InspectorTarget | null
}>()

const { t } = useI18n()
const k = (key: string) => `gui.inspector.commandCard.${key}`

const selectedCard = computed(() => commandCardOf(props.target))
const onFailureOptions = computed(() => [
  { value: 'stop', label: t(k('window.on_failure_stop')) },
  { value: 'continue', label: t(k('window.on_failure_continue')) },
])

const stateOf = (win: CommandCardWindow): CommandCardState => commandCardState(win.card)
const ready = (win: CommandCardWindow) => win.baseVersion !== null
const isRunning = (win: CommandCardWindow) => stateOf(win).data?.running === true || stateOf(win).starting
const hasCommands = (win: CommandCardWindow) => (stateOf(win).data?.commands.length ?? 0) > 0

/** The selected view of the window's card is read only, or the reader may not change the Flow. A Graph run's view is
 * not: a card the run stopped at is fixed and run again while the run waits (commandCardViewLocked). */
function readOnly(win: CommandCardWindow): boolean {
  if (stateOf(win).data?.editable !== true) return true
  return sameCommandCard(win.card, selectedCard.value) && commandCardViewLocked(props.target)
}

const locked = (win: CommandCardWindow) => readOnly(win) || isRunning(win)
const canRun = (win: CommandCardWindow) => !readOnly(win)

function lockText(win: CommandCardWindow): string | undefined {
  if (!stateOf(win).data) return undefined
  if (readOnly(win)) return t(k('window.read_only'))
  return isRunning(win) ? t(k('window.running_lock')) : undefined
}

// A commands window fills its form from the stored list once it is read (a list read later never replaces what is
// being typed: [되돌리기] reads it again).
watch(
  () => commandCardWindows.map((win) => [win.id, win.baseVersion === null ? stateOf(win).data?.version ?? null : -1]),
  () => {
    for (const win of commandCardWindows) {
      const state = stateOf(win)
      if (state.status === 'idle') void commandCardLoad(win.card)
      if (win.kind === 'runs' && state.runsStatus === 'idle') void commandCardLoadRuns(win.card)
      if (win.kind === 'commands' && win.baseVersion === null && state.data) resetCommandCardWindow(win, state.data.commands, state.data.version)
    }
  },
  { immediate: true, deep: true },
)

const picked = (win: CommandCardWindow): CommandDraft | null => win.drafts.find((draft) => draft.id === win.selected) ?? null
const pickedIndex = (win: CommandCardWindow): number => win.drafts.findIndex((draft) => draft.id === win.selected)

/** The picked command's problem, named once [저장] was pressed (or the server refused that command). */
function shownProblem(win: CommandCardWindow): CommandProblem | null {
  const draft = picked(win)
  return draft && win.checked ? commandProblem(draft) : null
}

function unchanged(win: CommandCardWindow): boolean {
  const stored = stateOf(win).data?.commands ?? []
  return win.drafts.length === stored.length && commandDraftsUnchanged(win.drafts, stored)
}

function outputText(output: string): string {
  const note = commandOutputNote(output)
  if (note) return t(k(note.key), note.params)
  return output || t(k('window.output_none'))
}

function failureText(failure: CommandCardFailure): string {
  const words = t(k(`failure.${failure.key}`))
  return failure.message ? `${words} — ${failure.message}` : words
}

function add(win: CommandCardWindow): void {
  if (locked(win) || win.drafts.length >= COMMANDS_MAX) return
  const draft = commandDraftOf(null)
  win.drafts.push(draft)
  win.selected = draft.id
  win.failure = null
}

function move(win: CommandCardWindow, delta: number): void {
  if (locked(win)) return
  win.drafts = commandsMoved(win.drafts, pickedIndex(win), delta)
}

function remove(win: CommandCardWindow): void {
  const index = pickedIndex(win)
  if (locked(win) || index === -1) return
  win.drafts.splice(index, 1)
  win.selected = (win.drafts[index] ?? win.drafts[index - 1])?.id ?? null
  win.failure = null
}

async function revert(win: CommandCardWindow): Promise<void> {
  win.busy = true
  await commandCardLoad(win.card)
  win.busy = false
  const data = stateOf(win).data
  if (data) resetCommandCardWindow(win, data.commands, data.version)
}

async function save(win: CommandCardWindow): Promise<void> {
  if (win.busy || locked(win)) return
  win.checked = true
  const wrong = win.drafts.find((draft) => commandProblem(draft) !== null)
  if (wrong) {
    win.selected = wrong.id
    return
  }
  win.failure = null
  win.busy = true
  const answer = await commandCardSave(win.card, win.drafts.map(commandFactsOf), win.baseVersion)
  win.busy = false
  if (answer.ok) {
    const keep = pickedIndex(win)
    resetCommandCardWindow(win, answer.value.commands, answer.value.version)
    win.selected = (win.drafts[keep] ?? win.drafts[0])?.id ?? null
    return
  }
  win.failure = answer.failure
  if (answer.failure.index !== null && win.drafts[answer.failure.index]) win.selected = win.drafts[answer.failure.index].id
}

const runsOf = (win: CommandCardWindow) => stateOf(win).runs ?? []
const shownRun = (win: CommandCardWindow) => runsOf(win).find((run) => run.commandRunId === win.runId) ?? runsOf(win)[0] ?? null
const runLine = (run: RunFacts) => commandRunLine(run)

function runOptions(win: CommandCardWindow) {
  return runsOf(win).map((run) => ({ value: run.commandRunId, label: t(k('window.run_pick'), { no: run.runNo, time: commandClock(run.startedAt, false) }) }))
}

function pickRun(win: CommandCardWindow, runId: string): void {
  win.runId = runId
  win.unfolded = []
}

function runSpan(run: { startedAt: string | null; finishedAt: string | null }): string {
  const seconds = commandSpanSeconds(run.startedAt, run.finishedAt)
  return seconds === null
    ? t(k('window.run_started'), { from: commandClock(run.startedAt) })
    : t(k('window.run_span'), { from: commandClock(run.startedAt), to: commandClock(run.finishedAt), seconds })
}

/** A failed command's output is shown at once; any other is unfolded by a click. */
function unfolded(win: CommandCardWindow, result: { index: number; status: string }): boolean {
  const failed = result.status === 'failed' || result.status === 'timed_out'
  return win.unfolded.includes(result.index) !== failed
}

function toggle(win: CommandCardWindow, index: number): void {
  win.unfolded = win.unfolded.includes(index) ? win.unfolded.filter((item) => item !== index) : [...win.unfolded, index]
}

async function rerun(win: CommandCardWindow): Promise<void> {
  if (isRunning(win)) return
  win.failure = null
  const answer = await commandCardStart(win.card)
  if (answer.ok) {
    win.runId = null
    win.unfolded = []
  } else win.failure = answer.failure
}
</script>

<style scoped>
.command-window-heading {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
  max-width: 100%;
}

.command-window-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.command-window-sub {
  overflow: hidden;
  color: var(--fg2-muted);
  font-size: 11.5px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.command-window {
  display: flex;
  flex-direction: column;
  gap: 10px;
  height: 100%;
  min-height: 0;
}

.command-window-notice {
  flex: none;
  margin: 0;
  padding: 8px 10px;
  border: 1px solid var(--fg2-status-info-border);
  border-radius: 8px;
  background: var(--fg2-status-info-bg);
  color: var(--fg2-text);
  font-size: 12px;
  line-height: 1.5;
}

.command-window-split {
  display: grid;
  flex: 1;
  grid-template-columns: minmax(200px, 2fr) minmax(260px, 3fr);
  gap: 12px;
  min-height: 0;
}

.command-window-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 0;
  padding-right: 4px;
  overflow: auto;
}

.command-window-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 7px 8px;
  border: 1px solid var(--fg2-line);
  border-radius: 8px;
  background: transparent;
  color: var(--fg2-text);
  font: inherit;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}

.command-window-item:hover { border-color: var(--fg2-line-strong, var(--fg2-line)); }
.command-window-item.is-selected { border-color: #15c9d4; background: color-mix(in srgb, #15c9d4 10%, transparent); }
.command-window-item.is-invalid { border-color: var(--fg2-status-danger-fg); }

.command-window-item-no {
  flex: none;
  width: 18px;
  color: var(--fg2-muted);
  font-weight: 700;
  text-align: center;
}

.command-window-item-text,
.command-window-mono {
  font-family: ui-monospace, Consolas, monospace;
}

.command-window-item-text,
.command-window-cut {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.command-window-chip {
  flex: none;
  padding: 1px 7px;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius-pill);
  color: var(--fg2-muted);
  font-size: 10.5px;
  font-weight: 700;
}

.command-window-chip[data-on-failure="continue"] {
  border-color: var(--fg2-status-warning-border, var(--fg2-line));
  color: var(--fg2-status-warning-fg);
}

.command-window-add { align-self: flex-start; }

.command-window-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
  padding-left: 12px;
  border-left: 1px solid var(--fg2-line);
  overflow: auto;
}

.command-window-form-head {
  display: flex;
  align-items: center;
  gap: 6px;
}

.command-window-form-title {
  flex: 1;
  font-size: 12.5px;
  font-weight: 700;
}

.command-window-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.command-window-field--grow { flex: 1; }

.command-window-pair {
  display: flex;
  gap: 10px;
}

.command-window-label {
  color: var(--fg2-muted);
  font-size: 11.5px;
  font-weight: 650;
}

.command-window-hint {
  margin: 0;
  color: var(--fg2-muted);
  font-size: 11px;
  line-height: 1.45;
}

.command-window-note {
  margin: 0;
  color: var(--fg2-muted);
  font-size: 12px;
}

.command-window-note.is-danger { color: var(--fg2-status-danger-fg); }

.command-window-bar {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  margin-top: auto;
  padding-top: 10px;
  border-top: 1px solid var(--fg2-line);
}

.command-window-form-head .command-window-remove {
  border-color: rgba(255, 110, 130, 0.45);
  background: rgba(225, 75, 96, 0.14);
  color: #ff9eae;
}

.command-window-run-bar,
.command-window-run-head {
  display: flex;
  flex: none;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
}

.command-window-run-pick { max-width: 240px; }
.command-window-spacer { flex: 1; }

.command-window-state {
  flex: none;
  color: var(--fg2-muted);
  font-size: 12px;
  font-weight: 700;
}

.command-window-state[data-tone="info"] { color: var(--fg2-status-info-fg); }
.command-window-state[data-tone="success"] { color: var(--fg2-status-success-fg); }
.command-window-state[data-tone="warning"] { color: var(--fg2-status-warning-fg); }
.command-window-state[data-tone="danger"] { color: var(--fg2-status-danger-fg); }

.command-window-table {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
  border: 1px solid var(--fg2-line);
  border-radius: 8px;
  overflow: auto;
}

.command-window-row {
  display: grid;
  grid-template-columns: 32px minmax(0, 1fr) 84px 52px 64px;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 7px 10px;
  border: 0;
  border-bottom: 1px solid var(--fg2-line);
  background: transparent;
  color: var(--fg2-text);
  font: inherit;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}

.command-window-row.is-head {
  color: var(--fg2-muted);
  font-size: 11px;
  font-weight: 700;
  cursor: default;
}

.command-window-output {
  margin: 0;
  padding: 8px 10px;
  border-bottom: 1px solid var(--fg2-line);
  background: color-mix(in srgb, var(--fg2-text) 5%, transparent);
  color: var(--fg2-text);
  font-family: ui-monospace, Consolas, monospace;
  font-size: 11.5px;
  line-height: 1.5;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
