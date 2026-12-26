<template>
  <!-- The command card's detail windows (useCommandCardWindows), drawn by the Frame's windows host whatever is selected.
       `commands`: the card's list is added to and edited here — the list at the left ([＋ 커맨드 추가], one line per
       command with what a failure does), the picked command's form at the right (Command · Work folder · Time limit ·
       On failure, ↑ ↓ Delete), [Rewind] · [Save] · [Close] below. Nothing is saved until [Save]. No guidance text: field
       names and buttons only, an error in one line, the work folder's placeholder; why a control is locked is its hover.
       `runs`: the run records — the run is picked at the top (the newest first), [다시 실행] starts a new run that is
       added as a new record; each command is one line with its result, exit code and time, and a failed one shows the
       last lines of its output below. A line (or its document icon) opens the `result` window: the whole command and
       its output (CommandResultView), replaced when another line is opened. Esc does not close a window. -->
  <ModelessShell
    v-for="win in commandCardWindows"
    :key="win.id"
    :ref="(shell) => holdShell(win.id, shell)"
    v-model:minimized="win.minimized"
    kind-color="#15c9d4"
    kind="window"
    :open="true"
    :initial-x="win.x"
    :initial-y="win.y"
    :initial-width="win.kind === 'runs' ? 680 : 760"
    :initial-height="win.kind === 'runs' ? 460 : 560"
    :min-width="480"
    :min-height="320"
    :close-on-escape="false"
    @close="closeCommandCardWindow(win)"
  >
    <template #header>
      <span class="command-window-heading" data-test="command-window-title">
        <span class="command-window-title">{{ titleOf(win) }}</span>
        <span v-if="win.card.short && win.card.title" class="command-window-sub">{{ win.card.title }}</span>
      </span>
    </template>

    <!-- commands -->
    <div v-if="win.kind === 'commands'" class="command-window" data-test="command-window-commands" :data-node="win.card.nodeKey">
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
              <span class="command-window-label command-window-label--count">
                <span>{{ t(k('window.field_command')) }}</span>
                <span :class="{ 'is-danger': picked(win)!.command.length > COMMAND_MAX_LENGTH }" data-test="command-window-count">{{ picked(win)!.command.length.toLocaleString() }} / {{ COMMAND_MAX_LENGTH.toLocaleString() }}</span>
              </span>
              <Textarea
                class="command-window-command"
                :model-value="picked(win)!.command"
                :rows="9"
                spellcheck="false"
                :invalid="shownProblem(win)?.startsWith('command_') === true"
                :disabled="locked(win) || win.busy"
                data-test="command-window-command"
                @keydown.enter="keepOneLine"
                @update:model-value="(value: string) => (picked(win)!.command = commandOneLine(value))"
              />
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
        </div>
      </div>
      <p v-if="win.failure" class="command-window-note is-danger" data-test="command-window-failure" :data-key="win.failure.key">{{ failureText(win.failure) }}</p>
      <div class="command-window-bar">
        <Button size="sm" variant="secondary" :disabled="win.busy || !ready(win) || unchanged(win)" data-test="command-window-revert" @click="revert(win)">{{ t(k('window.revert')) }}</Button>
        <Button size="sm" variant="primary" :loading="win.busy" :disabled="locked(win) || !ready(win) || unchanged(win)" :title="lockText(win)" data-test="command-window-save" @click="save(win)">{{ t(k('window.save')) }}</Button>
        <Button size="sm" variant="secondary" data-test="command-window-close" @click="closeCommandCardWindow(win)">{{ t(k('window.close')) }}</Button>
      </div>
    </div>

    <!-- result -->
    <CommandResultView
      v-else-if="win.kind === 'result' && openedResult(win)"
      :run-id="win.runId ?? ''"
      :result="openedResult(win)!"
      :total="openedRun(win)!.results.length"
      :data-node="win.card.nodeKey"
      @show="(index: number) => (win.resultIndex = index)"
      @close="closeCommandCardWindow(win)"
    />
    <p v-else-if="win.kind === 'result'" class="command-window-note">{{ t(k(stateOf(win).runsStatus === 'loading' ? 'window.loading' : 'window.runs_none')) }}</p>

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
            <span role="columnheader" />
          </div>
          <template v-for="result in shownRun(win)!.results" :key="result.index">
            <div class="command-window-row" :class="{ 'is-open': isOpened(win, result.index) }" role="row" data-test="command-window-result" :data-status="result.status" @click="showResult(win, result.index)">
              <span role="cell">{{ result.index }}</span>
              <span role="cell" class="command-window-mono command-window-cut" :title="result.command">{{ result.command }}</span>
              <span role="cell" class="command-window-state" :data-tone="commandResultView(result.status).tone">{{ t(k(commandResultView(result.status).key)) }}</span>
              <span role="cell">{{ result.exitCode ?? '—' }}</span>
              <span role="cell">{{ commandSeconds(result.durationMs) === null ? '—' : t(k('window.seconds'), { n: commandSeconds(result.durationMs)! }) }}</span>
              <span role="cell">
                <InspectorOpenButton :aria-label="t(k('window.result_open'), { n: result.index })" data-test="command-window-result-open" />
              </span>
            </div>
            <pre v-if="failedLines(result)" class="command-window-tail" data-test="command-window-tail">{{ failedLines(result) }}</pre>
          </template>
        </div>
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
import { computed, nextTick, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../../../../components/ui/Button.vue'
import Input from '../../../../../components/ui/Input.vue'
import ModelessShell from '../../../../../components/ui/ModelessShell.vue'
import Select from '../../../../../components/ui/Select.vue'
import Textarea from '../../../../../components/ui/Textarea.vue'
import InspectorOpenButton from '../../parts/InspectorOpenButton.vue'
import CommandResultView from './CommandResultView.vue'
import type { InspectorTarget } from '../../inspectorTarget'
import {
  COMMAND_MAX_LENGTH,
  COMMANDS_MAX,
  commandCardViewLocked,
  commandClock,
  commandDraftOf,
  commandDraftsUnchanged,
  commandFactsOf,
  commandFailed,
  commandLastLines,
  commandOneLine,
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
  type ResultFacts,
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
import { closeCommandCardWindow, commandCardWindows, openCommandResultWindow, resetCommandCardWindow, type CommandCardWindow } from './useCommandCardWindows'
import { injectFlowWritable } from '../../inspectorHost'

const props = defineProps<{
  target: InspectorTarget | null
}>()

const { t } = useI18n()
const k = (key: string) => `gui.inspector.commandCard.${key}`

const selectedCard = computed(() => commandCardOf(props.target))
const writable = injectFlowWritable()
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
      if (win.kind !== 'commands' && state.runsStatus === 'idle') void commandCardLoadRuns(win.card)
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

/** The lines shown below a failed command: the end of its output ('' for any other command). */
function failedLines(result: ResultFacts): string {
  if (!commandFailed(result.status)) return ''
  const note = commandOutputNote(result.outputTail)
  return note ? t(k(note.key), note.params) : commandLastLines(result.outputTail)
}

/** The command is stored as one line: Enter adds none (it still ends an input method's composition). */
function keepOneLine(event: KeyboardEvent): void {
  if (!event.isComposing) event.preventDefault()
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
  const answer = await commandCardSave(win.card, win.drafts.map(commandFactsOf), win.baseVersion, writable)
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

// The `result` window: the run and the command it was opened on.
const openedRun = (win: CommandCardWindow) => runsOf(win).find((run) => run.commandRunId === win.runId) ?? null
const openedResult = (win: CommandCardWindow): ResultFacts | null => openedRun(win)?.results.find((result) => result.index === win.resultIndex) ?? null

function titleOf(win: CommandCardWindow): string {
  const card = win.card.short || win.card.title
  if (win.kind === 'commands') return t(k('window.commands_title'), { card })
  const run = win.kind === 'result' ? openedRun(win) : null
  return run ? t(k('window.result_title'), { card, no: run.runNo, n: win.resultIndex ?? '' }) : t(k('window.runs_title'), { card })
}

/** The card's `result` window shows this command of the run listed here. */
function isOpened(win: CommandCardWindow, index: number): boolean {
  const runId = shownRun(win)?.commandRunId
  return commandCardWindows.some((other) => other.kind === 'result' && sameCommandCard(other.card, win.card) && other.runId === runId && other.resultIndex === index)
}

const shells = new Map<string, { bringToFront: () => void }>()

function holdShell(id: string, shell: unknown): void {
  if (shell) shells.set(id, shell as { bringToFront: () => void })
  else shells.delete(id)
}

async function showResult(win: CommandCardWindow, index: number): Promise<void> {
  const run = shownRun(win)
  if (!run) return
  const opened = openCommandResultWindow(win.card, run.commandRunId, index)
  await nextTick()
  shells.get(opened.id)?.bringToFront()
}

function runOptions(win: CommandCardWindow) {
  return runsOf(win).map((run) => ({ value: run.commandRunId, label: t(k('window.run_pick'), { no: run.runNo, time: commandClock(run.startedAt, false) }) }))
}

function pickRun(win: CommandCardWindow, runId: string): void {
  win.runId = runId
}

function runSpan(run: { startedAt: string | null; finishedAt: string | null }): string {
  const seconds = commandSpanSeconds(run.startedAt, run.finishedAt)
  return seconds === null
    ? t(k('window.run_started'), { from: commandClock(run.startedAt) })
    : t(k('window.run_span'), { from: commandClock(run.startedAt), to: commandClock(run.finishedAt), seconds })
}

async function rerun(win: CommandCardWindow): Promise<void> {
  if (isRunning(win)) return
  win.failure = null
  const answer = await commandCardStart(win.card, writable)
  if (answer.ok) win.runId = null
  else win.failure = answer.failure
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
  font-size: var(--fg2-theme-fs-sub, 11.5px);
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
.command-window-item.is-selected { border-color: var(--fg2-accent, #15c9d4); background: var(--fg2-selected, color-mix(in srgb, #15c9d4 10%, transparent)); }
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
  font-size: var(--fg2-theme-fs-xs, 10.5px);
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
  font-size: var(--fg2-theme-fs-body, 12.5px);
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
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  font-weight: 650;
}

.command-window-label--count {
  display: flex;
  justify-content: space-between;
  gap: 8px;
}

.command-window-label .is-danger { color: var(--fg2-status-danger-fg); }

.command-window-field .command-window-command {
  padding: 8px 10px;
  font-family: ui-monospace, Consolas, monospace;
  font-size: 12px;
  line-height: 1.5;
  word-break: break-all;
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
  border-color: var(--fg2-theme-danger-line, rgba(255, 110, 130, 0.45));
  background: var(--fg2-theme-danger-bg, rgba(225, 75, 96, 0.14));
  color: var(--fg2-theme-danger, #ff9eae);
}

.command-window-run-bar,
.command-window-run-head {
  display: flex;
  flex: none;
  align-items: center;
  gap: 8px;
  font-size: var(--fg2-theme-fs-body, 12.5px);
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
  grid-template-columns: 24px minmax(0, 1fr) 72px 40px 52px 28px;
  align-items: center;
  gap: 8px;
  padding: 5px 10px;
  border-bottom: 1px solid var(--fg2-line);
  color: var(--fg2-text);
  font-size: 12px;
  cursor: pointer;
}

.command-window-row:not(.is-head):hover { background: color-mix(in srgb, var(--fg2-text) 5%, transparent); }
.command-window-row.is-open,
.command-window-row.is-open:hover { background: var(--fg2-selected, color-mix(in srgb, #15c9d4 10%, transparent)); }

.command-window-row.is-head {
  color: var(--fg2-muted);
  font-size: 11px;
  font-weight: 700;
  cursor: default;
}

.command-window-tail {
  flex: none;
  margin: 0;
  padding: 6px 10px 8px 42px;
  border-bottom: 1px solid var(--fg2-line);
  background: var(--fg2-status-danger-bg);
  color: var(--fg2-status-danger-fg);
  font-family: ui-monospace, Consolas, monospace;
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  line-height: 1.5;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

@media (max-width: 600px) {
  .command-window-row { grid-template-columns: 18px minmax(0, 1fr) auto 28px; }
  .command-window-row > :nth-child(4),
  .command-window-row > :nth-child(5) { display: none; }
  .command-window-tail { padding-left: 10px; }
}
</style>
