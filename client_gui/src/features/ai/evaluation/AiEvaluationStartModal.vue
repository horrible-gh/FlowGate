<template>
  <ModalShell :open="open" size="md" @close="onClose">
    <template #header="{ titleId }">
      <div class="dialog-header">
        <h2 :id="titleId" class="dialog-title">{{ t('gui.ai.evaluation.new_evaluation') }}</h2>
      </div>
    </template>

    <div class="start-body">
      <div v-if="error" class="form-error" role="alert">{{ error }}</div>
      <div v-if="failures.length" class="form-error" role="alert">
        <div v-for="item in failures" :key="item.target_provider_id">
          {{ providerName(item.target_provider_id) }}: {{ failureLabel(item.code) }}
        </div>
      </div>

      <div v-if="!editing" class="field">
        <span class="field-label">{{ t('gui.ai.evaluation.start_task_label') }}</span>
        <div class="choice-row">
          <label v-for="option in sourceOptions" :key="option.value" class="choice">
            <input v-model="source" type="radio" :value="option.value" :disabled="busy" @change="autoSource = false" />
            <span>{{ option.label }}</span>
          </label>
        </div>
        <Select
          v-if="source === 'saved'"
          v-model="setId"
          :options="setOptions"
          :placeholder="t('gui.ai.evaluation.start_task_saved')"
          :invalid="submitted && !selectedSet"
          :disabled="busy"
        />
      </div>

      <template v-if="writing">
        <label class="field">
          <span class="field-label">{{ t('gui.ai.evaluation.start_task_name') }} *</span>
          <Input v-model="form.name" :invalid="!!fieldError('name')" :disabled="busy" />
          <small v-if="fieldError('name')" class="field-error">{{ fieldError('name') }}</small>
        </label>
        <label class="field">
          <span class="field-label">{{ t('gui.ai.evaluation.start_task_instruction') }} *</span>
          <Textarea v-model="form.instruction" :rows="6" :invalid="!!fieldError('instruction')" :disabled="busy" />
          <small v-if="fieldError('instruction')" class="field-error">{{ fieldError('instruction') }}</small>
        </label>
        <label class="field">
          <span class="field-label">{{ t('gui.ai.evaluation.start_task_constraints') }}</span>
          <Textarea v-model="form.constraints" :rows="4" :invalid="constraintErrors.length > 0" :disabled="busy" />
          <small v-for="(line, i) in constraintErrors" :key="i" class="field-error">{{ line }}</small>
        </label>
        <label v-if="editing" class="choice">
          <input v-model="form.resetPackage" type="checkbox" :disabled="busy" />
          <span>{{ t('gui.ai.evaluation.start_task_reset_package') }}</span>
        </label>
      </template>

      <div class="field">
        <span class="field-label">{{ t('gui.ai.evaluation.start_env') }}</span>
        <span class="field-static">{{ t('gui.ai.evaluation.start_env_value') }}</span>
      </div>

      <div v-if="!saveOnly" class="field">
        <span class="field-label">{{ t('gui.ai.evaluation.start_limit') }}</span>
        <div class="choice-row">
          <label v-for="min in LIMIT_OPTIONS" :key="min" class="choice">
            <input v-model="limitMin" type="radio" :value="min" :disabled="busy" />
            <span>{{ t('gui.ai.evaluation.limit_minutes', { n: min }) }}</span>
          </label>
        </div>
      </div>

      <div class="field">
        <span class="field-label">{{ t('gui.ai.evaluation.start_checks') }}</span>
        <template v-if="setChecks">
          <code class="check-command">{{ setChecks.command }}</code>
          <small v-if="setChecks.files?.length" class="check-files">
            {{ setChecks.files.map((file) => file.path).join(', ') }}
          </small>
        </template>
        <span v-else class="field-static">{{ t('gui.ai.evaluation.start_checks_judge') }}</span>
      </div>

      <label class="field">
        <span class="field-label">{{ t('gui.ai.evaluation.start_judge') }}</span>
        <Select v-model="judgeId" :options="judgeOptions" :placeholder="t('gui.ai.evaluation.choose_ai')" :disabled="busy" />
      </label>

      <div class="field">
        <span class="field-label">{{ t('gui.ai.evaluation.start_targets') }}</span>
        <template v-for="group in targetGroups" :key="group.key">
          <small v-if="grouped" class="choice-group">{{ group.label }}</small>
          <div class="target-list">
            <label v-for="item in group.items" :key="item.id" class="choice">
              <input v-model="targetIds" type="checkbox" :value="item.id" :disabled="busy" />
              <span>{{ item.name }}</span>
            </label>
          </div>
        </template>
      </div>

      <p v-if="judgePool.length < 2" class="start-note">{{ t('gui.ai.evaluation.need_two') }}</p>
      <p v-else-if="needsTask" class="start-error" role="alert">{{ t('gui.ai.evaluation.batch_needs_task') }}</p>
    </div>

    <template #footer>
      <div class="dialog-actions">
        <Button variant="secondary" :disabled="busy" @click="onClose">{{ t('gui.common.cancel') }}</Button>
        <Button variant="primary" :loading="busy" :disabled="!canSubmit" @click="submit">
          {{ saveOnly ? t('gui.ai.evaluation.start_save_only') : t('gui.ai.evaluation.start_submit_count', { n: targetIds.length }) }}
        </Button>
      </div>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import Input from '@/components/ui/Input.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import Select from '@/components/ui/Select.vue'
import Textarea from '@/components/ui/Textarea.vue'
import { AiRequestError, saveEvaluationSet, startEvaluationBatch, type AiFieldError } from '../api'
import { EVALUATION_SET_LIMITS as LIMITS } from '../limits'
import type { AiEvaluationBatchResult, AiEvaluationSet, ProviderItem, TargetLimitMin } from '../types'

type TaskSource = 'saved' | 'new' | 'judge'
const LIMIT_OPTIONS: readonly TargetLimitMin[] = [30, 60, 120]
type TextField = 'name' | 'instruction'

const props = defineProps<{
  open: boolean
  providers: ProviderItem[]
  ownProviders?: ProviderItem[]
  sets: AiEvaluationSet[]
  canManage: boolean
  mode: 'new' | 'edit' | 'add_ai'
  presetSetId?: string | null
}>()

const emit = defineEmits<{
  close: []
  started: [result: AiEvaluationBatchResult]
  saved: [set: AiEvaluationSet]
}>()

const { t, te, locale } = useI18n()

const source = ref<TaskSource>('judge')
const setId = ref('')
const editing = ref(false)
// The default task choice follows `sets` until the user picks one.
const autoSource = ref(true)
const form = reactive({ name: '', instruction: '', constraints: '', resetPackage: false })
const formSetId = ref<string | null>(null)
// A task saved from a judge run may exceed the instruction limit; the server keeps it if unchanged.
const loadedInstruction = ref('')
const judgeId = ref('')
const limitMin = ref<TargetLimitMin>(30)
const targetIds = ref<string[]>([])
const busy = ref(false)
const submitted = ref(false)
const error = ref('')
const failures = ref<AiEvaluationBatchResult['failed']>([])
const serverFields = ref<Partial<Record<TextField, string>>>({})
const serverConstraints = ref<string[]>([])
// Sets saved here but not yet in `sets`, and results held back while the window stays open.
const localSets = ref<AiEvaluationSet[]>([])
const pendingSaved = ref<AiEvaluationSet | null>(null)
const pendingStarted = ref<AiEvaluationBatchResult['started']>([])

const allSets = computed(() => [
  ...props.sets,
  ...localSets.value.filter((item) => !props.sets.some((s) => s.set_id === item.set_id)),
])
const selectedSet = computed(() => allSets.value.find((item) => item.set_id === setId.value) ?? null)
// Read-only: the checks are written by the judge AI on the first run and then stay with the task.
const setChecks = computed(() => (source.value === 'saved' ? selectedSet.value?.checks ?? null : null))
const writing = computed(() => editing.value || source.value === 'new')
const saveOnly = computed(() => editing.value && targetIds.value.length === 0)
const needsTask = computed(() => source.value === 'judge' && targetIds.value.length > 1)

const sourceOptions = computed(() => [
  { value: 'saved' as const, label: t('gui.ai.evaluation.start_task_saved') },
  ...(props.canManage ? [{ value: 'new' as const, label: t('gui.ai.evaluation.start_task_new') }] : []),
  { value: 'judge' as const, label: t('gui.ai.evaluation.start_task_judge') },
])
const setOptions = computed(() => allSets.value.map((item) => ({ value: item.set_id, label: item.name })))
const ownChoices = computed(() =>
  (props.ownProviders ?? []).filter((p) => !props.providers.some((s) => s.id === p.id))
)
// Judge: system AI and my AI. Target: my AI, plus system AI for an administrator.
const judgePool = computed(() => [...props.providers, ...ownChoices.value])
const targetPool = computed(() => (props.canManage ? judgePool.value : ownChoices.value))
const grouped = computed(() => ownChoices.value.length > 0)

function choiceGroups(withSystem: boolean) {
  return [
    { key: 'system', label: t('gui.ai.evaluation.start_group_system'), items: withSystem ? props.providers : [] },
    { key: 'mine', label: t('gui.ai.evaluation.start_group_mine'), items: ownChoices.value },
  ].filter((group) => group.items.length)
}

const judgeOptions = computed(() => {
  const toOption = (p: ProviderItem) => ({ value: p.id, label: p.name })
  if (!grouped.value) return props.providers.map(toOption)
  return choiceGroups(true).flatMap((group) => [
    { value: `group:${group.key}`, label: group.label, disabled: true, muted: true },
    ...group.items.map(toOption),
  ])
})
const targetGroups = computed(() =>
  choiceGroups(props.canManage)
    .map((group) => ({ ...group, items: group.items.filter((p) => p.id !== judgeId.value) }))
    .filter((group) => group.items.length)
)

const instructionOverLimit = computed(() => {
  const text = form.instruction.trim()
  return text.length > LIMITS.instructionMax && !(editing.value && text === loadedInstruction.value)
})

const constraintLines = computed(() => form.constraints.split('\n').map((line) => line.trim()).filter(Boolean))

function reasonText(reason: string, max?: number): string {
  const key = `gui.ai.evaluation.set_errors.${reason}`
  return te(key) ? t(key, { max: max ?? '' }) : reason
}

function textError(value: string, max: number): string | null {
  if (!value.trim()) return submitted.value ? reasonText('required') : null
  if (value.trim().length > max) return reasonText('too_long', max)
  return null
}

const clientFields = computed<Partial<Record<TextField, string>>>(() => {
  const fields: Partial<Record<TextField, string>> = {}
  const name = textError(form.name, LIMITS.nameMax)
  if (name) fields.name = name
  const instruction = instructionOverLimit.value
    ? reasonText('too_long', LIMITS.instructionMax)
    : textError(form.instruction, Number.POSITIVE_INFINITY)
  if (instruction) fields.instruction = instruction
  return fields
})

const clientConstraints = computed(() => {
  const list: string[] = []
  constraintLines.value.forEach((line, index) => {
    if (line.length > LIMITS.constraintMax) {
      list.push(`${t('gui.ai.evaluation.set_constraint_n', { n: index + 1 })}: ${reasonText('too_long', LIMITS.constraintMax)}`)
    }
  })
  if (constraintLines.value.length > LIMITS.constraintsMax) list.push(reasonText('too_many', LIMITS.constraintsMax))
  return list
})

const constraintErrors = computed(() => (clientConstraints.value.length ? clientConstraints.value : serverConstraints.value))

function fieldError(field: TextField): string | null {
  return clientFields.value[field] ?? serverFields.value[field] ?? null
}

// Length/count problems block the button outright; an empty required field
// or an unpicked saved task is reported on click (AiEvaluationSetsDialog style).
const hasLimitError = computed(() =>
  form.name.trim().length > LIMITS.nameMax ||
  instructionOverLimit.value ||
  clientConstraints.value.length > 0
)

const missingRequired = computed(() => {
  if (writing.value) return !form.name.trim() || !form.instruction.trim()
  return source.value === 'saved' && !selectedSet.value
})

const canSubmit = computed(() => {
  if (busy.value) return false
  if (writing.value && (!props.canManage || hasLimitError.value)) return false
  if (saveOnly.value) return true
  if (!judgePool.value.some((p) => p.id === judgeId.value) || !targetIds.value.length) return false
  const ids = new Set(targetPool.value.map((p) => p.id))
  if (targetIds.value.some((id) => id === judgeId.value || !ids.has(id))) return false
  return !needsTask.value
})

function providerName(id: string): string {
  return judgePool.value.find((p) => p.id === id)?.name || id
}

function failureLabel(code: string): string {
  for (const key of [`gui.ai.errors.${code}`, `gui.ai.evaluation.reason.${code}`]) {
    if (te(key)) return t(key)
  }
  return code
}

function fillForm(set: AiEvaluationSet | null): void {
  formSetId.value = set?.set_id ?? null
  form.name = set?.name ?? ''
  form.instruction = set?.instruction ?? ''
  loadedInstruction.value = form.instruction
  form.constraints = (set?.constraints ?? []).join('\n')
  form.resetPackage = false
}

function resetErrors(): void {
  error.value = ''
  failures.value = []
  serverFields.value = {}
  serverConstraints.value = []
}

function init(): void {
  resetErrors()
  submitted.value = false
  busy.value = false
  localSets.value = []
  pendingSaved.value = null
  pendingStarted.value = []
  targetIds.value = []
  limitMin.value = 30
  autoSource.value = true
  const preset = props.mode !== 'new' ? props.presetSetId || '' : ''
  editing.value = props.mode === 'edit' && props.canManage && !!preset
  setId.value = preset || props.sets[0]?.set_id || ''
  source.value = setId.value ? 'saved' : 'judge'
  fillForm(editing.value ? selectedSet.value : null)
  judgeId.value = judgePool.value[0]?.id ?? ''
}

watch(() => props.open, (open) => { if (open) init() }, { immediate: true })

// `sets` may arrive after the window opened.
watch(() => props.sets, () => {
  if (!props.open || busy.value) return
  if (!setId.value && props.sets.length && autoSource.value) {
    setId.value = props.sets[0].set_id
    source.value = 'saved'
  }
  if (editing.value && formSetId.value !== setId.value && selectedSet.value) fillForm(selectedSet.value)
})

watch([judgePool, targetPool], ([judges, targets]) => {
  if (!judges.some((p) => p.id === judgeId.value)) judgeId.value = judges[0]?.id ?? ''
  const ids = new Set(targets.map((p) => p.id))
  targetIds.value = targetIds.value.filter((id) => ids.has(id))
})

watch(judgeId, (id) => {
  targetIds.value = targetIds.value.filter((item) => item !== id)
})

watch(source, () => {
  serverFields.value = {}
  serverConstraints.value = []
})

function applyServerErrors(fieldErrors: AiFieldError[]): void {
  const fields: Partial<Record<TextField, string>> = {}
  const constraints: string[] = []
  for (const item of fieldErrors) {
    const text = reasonText(item.reason, item.max)
    if (item.field === 'name' || item.field === 'instruction') fields[item.field] = text
    else if (item.field === 'constraints') {
      constraints.push(item.index !== undefined
        ? `${t('gui.ai.evaluation.set_constraint_n', { n: item.index + 1 })}: ${text}`
        : text)
    }
  }
  serverFields.value = fields
  serverConstraints.value = constraints
}

// Emits held results. Returns true when `started` was emitted.
function flush(failed: AiEvaluationBatchResult['failed']): boolean {
  const saved = pendingSaved.value
  const started = pendingStarted.value
  pendingSaved.value = null
  pendingStarted.value = []
  if (saved) emit('saved', saved)
  if (!started.length && !failed.length) return false
  emit('started', { started, failed })
  return true
}

// Finished without failures. The panel closes on `started` with no failures
// but not on `saved`, so close here when no `started` went out (save only).
function finish(): void {
  if (!flush([])) emit('close')
}

async function saveTask(): Promise<AiEvaluationSet | null> {
  const id = editing.value ? setId.value : null
  try {
    const saved = await saveEvaluationSet(id, {
      name: form.name.trim(),
      instruction: form.instruction.trim(),
      constraints: constraintLines.value,
      ...(editing.value && form.resetPackage ? { reset_package: true } : {}),
    })
    localSets.value = [...localSets.value.filter((item) => item.set_id !== saved.set_id), saved]
    pendingSaved.value = saved
    // Saved once: further attempts start on the stored task.
    editing.value = false
    source.value = 'saved'
    setId.value = saved.set_id
    fillForm(null)
    return saved
  } catch (err: unknown) {
    error.value = err instanceof Error ? err.message : t('gui.ai.request_failed.evaluation_set_save')
    if (err instanceof AiRequestError && err.fieldErrors.length) applyServerErrors(err.fieldErrors)
    return null
  }
}

async function submit(): Promise<void> {
  submitted.value = true
  if (!canSubmit.value || missingRequired.value) return
  busy.value = true
  resetErrors()
  try {
    const onlySave = saveOnly.value
    if (writing.value && !(await saveTask())) return
    if (onlySave) {
      finish()
      return
    }
    const result = await startEvaluationBatch({
      targetProviderIds: [...targetIds.value],
      judgeProviderId: judgeId.value,
      evaluationSetId: source.value === 'saved' ? setId.value : null,
      locale: String(locale.value || ''),
      targetLimitMin: limitMin.value,
    })
    pendingStarted.value = [...pendingStarted.value, ...result.started]
    if (result.failed.length) {
      failures.value = result.failed
      targetIds.value = result.failed.map((item) => item.target_provider_id).filter((id) => id !== judgeId.value)
      return
    }
    finish()
  } catch (err: unknown) {
    error.value = err instanceof Error ? err.message : t('gui.ai.evaluation.start_failed')
  } finally {
    busy.value = false
  }
}

function onClose(): void {
  if (busy.value) return
  flush(failures.value)
  emit('close')
}
</script>

<style scoped>
.dialog-header {
  padding: 16px 20px 12px;
  border-bottom: 1px solid var(--fg2-line);
}

.dialog-title {
  margin: 0;
  font-size: 16px;
  font-weight: 800;
}

.start-body {
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-height: 70vh;
  overflow-y: auto;
}

.field {
  display: grid;
  gap: 6px;
}

.field-label {
  font-size: var(--fg2-theme-fs-body, 12.5px);
  font-weight: 650;
  color: var(--fg2-control-fg, #c8d7e7);
}

.field-static {
  font-size: var(--fg2-theme-fs-body, 12.5px);
  color: var(--fg2-text);
}

.check-command {
  padding: 6px 10px;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-theme-r, 6px);
  background: var(--fg2-field, #091522);
  font-family: var(--fg2-font-mono, monospace);
  font-size: 12px;
  word-break: break-all;
}

.check-files {
  color: var(--fg2-muted);
  font-family: var(--fg2-font-mono, monospace);
  word-break: break-all;
}

.choice-row {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
}

.choice {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--fg2-theme-fs-body, 12.5px);
  color: var(--fg2-text);
  cursor: pointer;
}

.target-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 6px 12px;
  max-height: 180px;
  overflow-y: auto;
}

.choice-group {
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  color: var(--fg2-muted);
}

.field-error,
.start-error {
  margin: 0;
  font-size: 12px;
  color: var(--fg2-theme-danger, #ff9aab);
}

.start-note {
  margin: 0;
  font-size: var(--fg2-theme-fs-body, 12.5px);
  color: var(--fg2-muted);
}

.form-error {
  padding: 8px 12px;
  border-radius: var(--fg2-theme-r, 6px);
  background: var(--fg2-theme-danger-bg, rgba(239, 68, 68, 0.15));
  border: 1px solid var(--fg2-theme-danger-line, rgba(239, 68, 68, 0.3));
  color: var(--fg2-theme-danger, #fca5a5);
  font-size: 12px;
  white-space: pre-line;
}

.dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding: 12px 20px;
  border-top: 1px solid var(--fg2-line);
}
</style>
