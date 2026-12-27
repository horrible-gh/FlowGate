<template>
  <ModelessShell ref="shell" kind-color="#f0a23a" :open="true" :title="[t(k('name')), groupName].filter(Boolean).join(' · ')"
    :initial-x="place.x" :initial-y="place.y" :initial-width="place.width" :initial-height="place.height" :min-width="360" :min-height="220"
    :close-on-escape="false" :close-disabled="busy" @close="emit('close')">
    <template #header><span class="heading">{{ t(k('name')) }}<small v-if="groupName" data-test="test-case-edit-group">{{ groupName }}</small></span></template>
    <div class="case" data-test="test-case-edit-window">
      <InspectorPaneState v-if="!draft" :state="failed ? 'error' : 'loading'" :retryable="failed" @retry="read" />
      <template v-else>
        <label><span>{{ t(k('title')) }}</span><Input v-model="draft.title" :disabled="readOnly" :invalid="titleTaken" data-test="test-case-edit-title" /></label>
        <div class="field" role="group" :aria-label="t(k('edit'))"><span>{{ t(k('edit')) }}</span><div class="openers">
          <button v-for="field in textFields" :key="field" type="button" class="opener" :class="{ open: openTexts.includes(field) }" :aria-pressed="openTexts.includes(field)"
            :data-test="`test-case-edit-${field}`" @click="toggleText(field)"><span class="pen" aria-hidden="true">✎</span>{{ textLabel(field) }}<span class="window-mark" aria-hidden="true" /></button>
        </div></div>
        <div class="field" role="group" :aria-label="t('gui.designer.test_cases.check_method')"><span>{{ t('gui.designer.test_cases.check_method') }}</span><div class="control">
          <InspectorSegment :model-value="mode" :options="modes" :disabled="readOnly" :aria-label="t('gui.designer.test_cases.check_method')" data-test="test-case-edit-mode" @update:model-value="pickMode" />
          <InspectorReason v-if="commandMissing" tone="danger" :text="t('gui.inspector.testSpec.reason.command_missing')" data-test="test-case-edit-command-missing" />
        </div></div>
        <div v-if="draft.checkMethod === 'code'" class="field" role="group" :aria-label="t(k('timeout'))"><span>{{ t(k('timeout')) }}</span><div class="control">
          <InspectorDurationInput :model-value="scenarioCaseTimeout(draft.timeoutSec, null)" :min="CASE_TIMEOUT.min" :max="CASE_TIMEOUT.max" :disabled="readOnly" :label="t(k('timeout'))" test-id="test-case-edit-timeout" @update:model-value="draft.timeoutSec = $event" />
        </div></div>
      </template>
      <div class="bar">
        <Button v-if="known" size="sm" class="delete" :variant="refused === 'delete' ? 'danger' : 'secondary'" :disabled="readOnly || !draft || busy || used" :title="used ? t('gui.designer.test_cases.in_use') : undefined" data-test="test-case-edit-delete" @click="remove">{{ t(k('delete')) }}</Button>
        <Button size="sm" :variant="refused === 'save' ? 'danger' : 'primary'" :disabled="readOnly || !valid || unchanged" :loading="busy" :title="draft && !valid ? t(k('required_fields')) : undefined" data-test="test-case-edit-save" @click="save">{{ t(k('save')) }}</Button>
        <Button size="sm" :disabled="busy" data-test="test-case-edit-close" @click="emit('close')">{{ t(k('close')) }}</Button>
      </div>
      <!-- Each text in a window of its own beside this one, as in the scenario's case window; [저장] here saves it. -->
      <ModelessShell v-for="field in draft ? openTexts : []" :key="field" kind-color="#3b82f6" :open="true" :title="`${textLabel(field)} · ${draft?.title ?? ''}`"
        :initial-x="placed[field]?.x ?? 0" :initial-y="placed[field]?.y ?? 0" :initial-width="placed[field]?.width ?? 420" :initial-height="320" :close-on-escape="false" @close="toggleText(field)">
        <template #header><span class="heading">{{ textLabel(field) }}<small>{{ draft?.title }}</small></span></template>
        <div class="text-window">
          <Textarea :model-value="draft?.[field] ?? ''" :rows="10" :class="{ mono: field === 'runCommand' }"
            :disabled="readOnly" :data-test="`test-case-text-${field}`" @update:model-value="setText(field, $event)" />
          <div class="text-bar"><Button size="sm" @click="toggleText(field)">{{ t(k('close')) }}</Button></div>
        </div>
      </ModelessShell>
    </div>
  </ModelessShell>
</template>
<script setup lang="ts">
// One case of the Flow: its title, texts, check and time limit. Only what was changed is sent. What a card did with the
// case (its run, result, files and remarks) is the scenario's case window's.
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import Button from '@/components/ui/Button.vue'
import Input from '@/components/ui/Input.vue'
import Textarea from '@/components/ui/Textarea.vue'
import InspectorPaneState from '@/components/inspector/InspectorPaneState.vue'
import InspectorReason from '@/components/inspector/InspectorReason.vue'
import { flowTestCaseAdd, flowTestCaseChange, flowTestCaseRead, flowTestCaseRemove, testScenarioErrorOf, type FlowTestCaseDetail, type FlowTestCaseRow } from '@/features/document'
import InspectorDurationInput from '../inspector/parts/InspectorDurationInput.vue'
import InspectorSegment from '../inspector/parts/InspectorSegment.vue'
import { besideSpot, CASE_TIMEOUT, scenarioCaseChanges, scenarioCaseDraft, scenarioCaseTimeout, type ScenarioCaseDraft } from '../inspector/features/testSpec/windows/scenarioWindowModel'
import { windowPlace, type RememberedCase } from './testCaseModel'

const props = defineProps<{
  flowId: string
  /** The case as the list names it; null for a new one. */
  known: RememberedCase | null
  /** Its row in the list now. */
  row: FlowTestCaseRow | null
  newTitle: string
  /** The group a new case goes in. */
  newGroup: string | null
  groupName: string
  readOnly: boolean
  /** A write is done: `after` is null for a deleted case. A prop, not an event: it is called for a window taken away meanwhile
   *  (its Flow's tab or its scenario window was closed) too. */
  written: (before: RememberedCase | null, after: RememberedCase | null) => void
}>()
const emit = defineEmits<{
  close: []
  /** A write starts or ends: until it ends, nothing that would take this window away can be pressed. */
  busy: [value: boolean]
}>()
const { t } = useI18n()
const k = (key: string) => `gui.inspector.testSpec.window.case.${key}`
const place = windowPlace(560, 300, 620, 300, { width: window.innerWidth, height: window.innerHeight })
const shell = ref<InstanceType<typeof ModelessShell> | null>(null)
let alive = true
onBeforeUnmount(() => { alive = false })

const detail = ref<FlowTestCaseDetail | null>(null)
const draft = ref<ScenarioCaseDraft | null>(props.known ? null : { ...scenarioCaseDraft(null), title: props.newTitle })
const failed = ref(false), busy = ref(false)
async function read() {
  if (!props.known) return
  failed.value = false
  try {
    const found = await flowTestCaseRead(props.flowId, props.known.key)
    if (!alive) return
    detail.value = found
    draft.value = scenarioCaseDraft(found.fields)
  } catch { if (alive) failed.value = true }
}
void read()

const used = computed(() => (props.row ?? detail.value?.row)?.cards.length !== 0)
// A case needs its title, procedure and expected result, as in the scenario's case window.
const valid = computed(() => !!draft.value && (['title', 'procedure', 'expected'] as const).every((field) => !!draft.value?.[field].trim()))
const unchanged = computed(() => !!props.known && !!draft.value && !Object.keys(scenarioCaseChanges(draft.value)).length)

// ── The check ──
const mode = computed(() => (draft.value?.checkMethod === 'code' ? 'code' : draft.value?.checker === 'external' ? 'external' : 'direct'))
const modes = computed(() => [{ value: 'code', label: t(k('code')) }, { value: 'direct', label: t(k('direct')) },
  ...(mode.value === 'external' ? [{ value: 'external', label: t(k('external')) }] : [])])
function pickMode(value: string) {
  const now = draft.value
  if (!now || props.readOnly || value === mode.value) return
  if (value === 'code') now.checkMethod = 'code'
  if (value === 'direct') {
    const { checkMethod, checker } = now.base
    now.checkMethod = 'manual'
    now.checker = checkMethod === 'manual' && checker !== 'external' ? checker : 'ai'
  }
}
/** A code case is not saved without its command. */
const commandMissing = ref(false)
watch(() => [draft.value?.runCommand, draft.value?.checkMethod], () => { commandMissing.value = false })

// ── The texts ──
type TextField = 'content' | 'procedure' | 'expected' | 'runCommand'
const textFields = computed<TextField[]>(() => ['content', 'procedure', 'expected', ...(draft.value?.checkMethod === 'code' ? ['runCommand' as const] : [])])
const textLabel = (field: TextField) => t(k(field === 'runCommand' ? 'command' : field))
const openTexts = ref<TextField[]>([])
const placed = ref<Partial<Record<TextField, { x: number; y: number; width: number }>>>({})
function toggleText(field: TextField) {
  if (openTexts.value.includes(field)) { openTexts.value = openTexts.value.filter((name) => name !== field); return }
  const now = shell.value?.geometry() ?? place, spot = besideSpot(now, window.innerWidth)
  if (spot.moved) shell.value?.setGeometry({ ...now, x: spot.moved.x, width: spot.moved.width })
  placed.value[field] = { x: spot.x, width: spot.width, y: Math.max(8, Math.min(now.y + openTexts.value.length * 28, window.innerHeight - 240)) }
  openTexts.value = [...openTexts.value, field]
}
function setText(field: TextField, value: string) { if (draft.value && !props.readOnly) draft.value[field] = value }
watch(() => draft.value?.checkMethod, (check) => { if (check !== 'code') openTexts.value = openTexts.value.filter((name) => name !== 'runCommand') })

// ── Save and delete: a refused one leaves the window and what was typed as they are, and its button turns red. ──
const refused = ref<'save' | 'delete' | null>(null)
/** The last save was refused for its title, and the title is still that one. */
const titleTaken = ref(false)
watch(() => draft.value?.title, () => { titleTaken.value = false })
function hold(value: boolean) { busy.value = value; emit('busy', value) }
/**
 * The case was saved by someone else first: the next save goes with the revision it has now. It writes the fields changed
 * here over theirs; the others are not sent, so they stay as saved.
 */
async function takeRevision() {
  if (!props.known || !draft.value) return
  try {
    const { version } = scenarioCaseDraft((await flowTestCaseRead(props.flowId, props.known.key)).fields)
    draft.value.version = version
  } catch { /* The next save is refused once more and reads it then. */ }
}
async function send(action: 'save' | 'delete', call: () => Promise<RememberedCase | null>) {
  const before = props.known
  refused.value = null; titleTaken.value = false
  hold(true)
  let after: RememberedCase | null
  try { after = await call() } catch (error) {
    const { code } = testScenarioErrorOf(error)
    if (code === 'flow_case_conflict') await takeRevision()
    titleTaken.value = code === 'flow_case_title_taken'
    refused.value = action
    hold(false)
    return
  }
  hold(false)
  if (alive) emit('close')
  props.written(before, after)
}
async function save() {
  const now = draft.value
  if (!now || busy.value || props.readOnly || !valid.value || unchanged.value) return
  commandMissing.value = now.checkMethod === 'code' && !now.runCommand.trim()
  if (commandMissing.value) return
  const before = props.known
  await send('save', async () => {
    const { row } = before ? await flowTestCaseChange(props.flowId, before.key, scenarioCaseChanges(now), now.version)
      : await flowTestCaseAdd(props.flowId, now, props.newGroup)
    return { key: row.key || (before?.key ?? ''), title: row.title || now.title }
  })
}
async function remove() {
  const before = props.known
  if (!before || busy.value || props.readOnly || used.value) return
  await send('delete', async () => { await flowTestCaseRemove(props.flowId, before.key); return null })
}
</script>
<style scoped>
.heading { display: inline-flex; align-items: center; gap: 8px; min-width: 0; max-width: 100%; } .heading small { overflow: hidden; color: var(--fg2-muted); font-size: 12px; font-weight: 400; text-overflow: ellipsis; white-space: nowrap; }
.case { display: flex; flex-direction: column; gap: 12px; min-height: 100%; color: var(--fg2-text); font-size: var(--fg2-control-font-size); }
label, .field { display: grid; grid-template-columns: 92px minmax(0, 1fr); gap: 12px; align-items: start; } label > span, .field > span { padding-top: 7px; color: var(--fg2-muted); }
.control { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; }
.openers { display: flex; flex-wrap: wrap; gap: 6px; padding-top: 2px; }
.opener { display: inline-flex; align-items: center; gap: 6px; padding: 4px 8px 4px 10px; border: 1px solid #35507a; border-radius: 6px; background: #15253c; color: #cfe1ff; font: inherit; white-space: nowrap; cursor: pointer; }
.opener:hover, .opener.open { border-color: var(--fg2-accent, #3b82f6); background: #1b3152; } .pen { color: #7fb0ff; font-size: 12px; }
.window-mark { display: inline-block; width: 13px; height: 11px; box-sizing: border-box; border: 1.5px solid #7fb0ff; border-top-width: 3px; border-radius: 2px; opacity: 0.85; }
.opener.open .window-mark { background: rgba(127, 176, 255, 0.33); }
.bar { display: flex; flex: none; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 8px; margin-top: auto; padding-top: 10px; border-top: 1px solid var(--fg2-line); }
.bar .delete { margin-right: auto; } .bar .delete:not(.ui-btn--danger) { border-color: rgba(255, 110, 130, 0.45); background: rgba(225, 75, 96, 0.14); color: #ff9eae; }
.text-window { display: flex; flex-direction: column; gap: 8px; height: 100%; min-height: 0; } .text-window .ui-textarea { flex: 1; min-height: 120px; resize: none; }
.mono { font-family: 'JetBrains Mono', ui-monospace, monospace; }
.text-bar { display: flex; flex: none; justify-content: flex-end; padding-top: 8px; border-top: 1px solid var(--fg2-line); }
@media (max-width: 520px) { label, .field { grid-template-columns: 1fr; gap: 4px; } }
</style>
