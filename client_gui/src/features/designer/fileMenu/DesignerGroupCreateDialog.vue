<template>
  <!-- File › New Group: the v0.1 module create (features/project createGroup)
       with the two fields that contract reads — display name and key — and the existing key
       suggestion (POST /slug/romanize), as the v0.1 create modal and the Project create child
       offer them. Emits the created Group; the Shell re-reads the tree and opens it. -->
  <ModalShell :open="open" size="md" :aria-describedby="submitError ? errorId : undefined" @close="emit('close')">
    <template #header="{ titleId }">
      <div class="dfm-head">
        <h2 :id="titleId" class="dfm-title">{{ t('gui.designer.file_menu.group_new_title') }}</h2>
        <IconButton :label="t('gui.designer.file_menu.close')" variant="ghost" @click="emit('close')">✕</IconButton>
      </div>
    </template>

    <template #default>
      <Alert v-if="submitError" :id="errorId" tone="danger" class="dfm-alert" data-test="designer-group-create-error">{{ submitErrorText }}</Alert>
      <form class="dfm-form" data-test="designer-group-create" @submit.prevent="submit">
        <div class="dfm-field">
          <label class="dfm-label" for="dgc-project">{{ t('gui.designer.file_menu.project') }}</label>
          <Select id="dgc-project" :model-value="projectId ?? ''" :options="projectOptions" :disabled="submitting"
            data-test="designer-group-create-project" @update:model-value="emit('update:projectId', $event)" />
        </div>

        <div class="dfm-field">
          <label class="dfm-label" for="dgc-title">{{ t('gui.designer.file_menu.name') }}</label>
          <Input
            id="dgc-title"
            :model-value="title"
            :invalid="showTitleError"
            data-modal-autofocus
            data-test="designer-group-create-title"
            @update:model-value="onTitleChange"
          />
          <p v-if="showTitleError" class="dfm-field-error">{{ t('gui.designer.file_menu.name_required') }}</p>
        </div>

        <div class="dfm-field">
          <label class="dfm-label" for="dgc-name">{{ t('gui.designer.file_menu.id') }}</label>
          <div class="dfm-id-row">
            <Input
              id="dgc-name"
              :model-value="name"
              :invalid="showNameError"
              data-test="designer-group-create-name"
              @update:model-value="onNameChange"
            />
            <Button type="button" variant="secondary" size="sm" :loading="suggesting" data-test="designer-group-create-suggest" @click="suggestNow">
              {{ t('gui.designer.file_menu.suggest') }}
            </Button>
          </div>
          <p v-if="showNameEmptyError" class="dfm-field-error">{{ t('gui.designer.file_menu.id_required') }}</p>
          <p v-else-if="showNameFormatError" class="dfm-field-error">{{ t('gui.designer.file_menu.id_format') }}</p>
        </div>

        <!-- Hidden only once the Project is known not to use Git; 「지정 안 함」 needs no branch list. -->
        <div v-if="baseState !== 'disabled'" class="dfm-field" data-test="designer-group-create-base-field">
          <label class="dfm-label" for="dgc-base">{{ t('gui.designer.file_menu.base_branch') }} <span class="dfm-optional">{{ t('gui.group_base.optional') }}</span></label>
          <div class="dfm-branch-row">
            <BranchSelect id="dgc-base" v-model="workBaseRef" class="dfm-branch-control" :options="baseOptions"
              :label="t('gui.designer.file_menu.base_branch')" :disabled="submitting" data-test="designer-group-create-base" />
            <!-- a Group stores local branches only, so nothing listed here can be imported (New Flow imports). -->
            <Button type="button" variant="secondary" size="sm" disabled data-test="designer-group-create-import">
              {{ t('gui.designer.file_menu.import') }}
            </Button>
          </div>
        </div>
      </form>
    </template>

    <template #footer>
      <div class="dfm-actions">
        <Button variant="secondary" data-test="designer-group-create-cancel" @click="emit('close')">{{ t('gui.designer.file_menu.cancel') }}</Button>
        <Button variant="primary" :disabled="submitting" :loading="submitting" data-test="designer-group-create-submit" @click="submit">
          {{ t('gui.designer.file_menu.create') }}
        </Button>
      </div>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Alert from '../../../components/ui/Alert.vue'
import Button from '../../../components/ui/Button.vue'
import IconButton from '../../../components/ui/IconButton.vue'
import Input from '../../../components/ui/Input.vue'
import ModalShell from '../../../components/ui/ModalShell.vue'
import Select, { type SelectOption } from '../../../components/ui/Select.vue'
import { useProjectStore, type CreatedGroup, type WorkBaseOptions } from '@/features/project'
import BranchSelect from './BranchSelect.vue'

const props = defineProps<{
  open: boolean
  projectId: string | null
}>()

const emit = defineEmits<{
  close: []
  created: [group: CreatedGroup]
  /** the 「Project」 field changed; the Group is created in the `projectId` the Shell gives back. */
  'update:projectId': [projectId: string]
}>()

const { t } = useI18n()
const projectStore = useProjectStore()
// the 「Project」 field — the open Projects (the dialog's own first if it is not among them).
const projectOptions = computed<SelectOption[]>(() => {
  const ids = projectStore.openProjectIds
  const pid = props.projectId
  return (pid && !ids.includes(pid) ? [pid, ...ids] : [...ids]).map((id) => ({ value: id, label: projectStore.projectNameOf(id) ?? id }))
})

const errorId = 'designer-group-create-error'

const title = ref('')
const name = ref('')
const nameTouched = ref(false)
const suggesting = ref(false)
const submitting = ref(false)
// the server's own words raw, otherwise the localized fallback key —
// rendered in the current locale while it stays on screen. (The adapter leaves only the server's
// words in Error.message; an empty one means there were none.)
type SubmitError = { readonly key: string } | { readonly raw: string }
const submitError = ref<SubmitError | null>(null)
const submitErrorText = computed(() => {
  const error = submitError.value
  return error ? ('raw' in error ? error.raw : t(error.key)) : ''
})

function failureOf(err: unknown, key: string): SubmitError {
  const message = err instanceof Error ? err.message.trim() : ''
  return message ? { raw: message } : { key }
}
const attemptedSubmit = ref(false)

// Same key rule as the server (module_routes.validate_module_name, M031).
const NAME_RE = /^[a-z0-9_-]+$/

const titleValid = computed(() => title.value.trim() !== '')
const nameEmpty = computed(() => name.value.trim() === '')
const nameFormatValid = computed(() => NAME_RE.test(name.value.trim()))
const showTitleError = computed(() => attemptedSubmit.value && !titleValid.value)
const showNameEmptyError = computed(() => attemptedSubmit.value && nameEmpty.value)
const showNameFormatError = computed(() => !nameEmpty.value && !nameFormatValid.value)
const showNameError = computed(() => showNameEmptyError.value || showNameFormatError.value)
const canSubmit = computed(() => titleValid.value && !nameEmpty.value && nameFormatValid.value && !submitting.value)

// The Group's base branch: '' = 「지정 안 함」, the value every open and every Project starts from.
const workBaseRef = ref('')
const baseState = ref<'loading' | 'ready' | 'disabled' | 'failed'>('loading')
const branches = ref<WorkBaseOptions['branches']>([])
const baseOptions = computed(() => [
  { value: '', label: t('gui.group_base.unset') },
  ...branches.value.map((branch) => ({
    value: branch.name, label: branch.name,
    ...(branch.isProjectBase ? { tag: t('gui.group_base.project_default') } : {}),
  })),
])
let baseRequest = 0

async function loadBranches() {
  const request = ++baseRequest
  workBaseRef.value = ''
  branches.value = []
  baseState.value = 'loading'
  const pid = props.projectId
  if (!props.open || !pid) return
  try {
    const options = await projectStore.loadWorkBaseOptions(pid, { force: true })
    if (request !== baseRequest) return
    // A Group cannot store a branch that is only on the remote.
    branches.value = options.branches.filter((branch) => !branch.remoteOnly)
    baseState.value = options.gitEnabled ? 'ready' : 'disabled'
  } catch {
    if (request === baseRequest) baseState.value = 'failed'
  }
}

watch([() => props.open, () => props.projectId], () => { void loadBranches() }, { immediate: true })

// Every open is a new session: a response of an earlier session never reaches this one.
let generation = 0
let suggestTimer: ReturnType<typeof setTimeout> | null = null
let suggestSeq = 0

function cancelSuggest() {
  if (suggestTimer) {
    clearTimeout(suggestTimer)
    suggestTimer = null
  }
  suggestSeq += 1
  suggesting.value = false
}

function reset() {
  title.value = ''
  name.value = ''
  nameTouched.value = false
  submitting.value = false
  submitError.value = null
  attemptedSubmit.value = false
  cancelSuggest()
}

watch(
  () => props.open,
  (isOpen) => {
    generation += 1
    if (isOpen) reset()
    else cancelSuggest()
  },
)

onBeforeUnmount(cancelSuggest)

async function applySuggestion(text: string, manual: boolean) {
  const myGeneration = generation
  const mySeq = ++suggestSeq
  if (manual) suggesting.value = true
  try {
    const suggested = await projectStore.suggestSlug(text)
    if (myGeneration !== generation || mySeq !== suggestSeq) return
    if (!manual && nameTouched.value) return
    if (suggested) {
      name.value = suggested
      if (manual) nameTouched.value = false
    }
  } catch {
    // Best-effort suggestion only; the key can still be typed.
  } finally {
    if (mySeq === suggestSeq) suggesting.value = false
  }
}

// While the key has not been typed by hand it follows the name (v0.1 create modal parity).
function onTitleChange(value: string) {
  title.value = value
  cancelSuggest()
  if (nameTouched.value) return
  const text = value.trim()
  if (!text) {
    name.value = ''
    return
  }
  suggestTimer = setTimeout(() => {
    suggestTimer = null
    if (!nameTouched.value) void applySuggestion(text, false)
  }, 400)
}

function onNameChange(value: string) {
  cancelSuggest()
  nameTouched.value = true
  name.value = value
}

function suggestNow() {
  const text = title.value.trim()
  if (!text) return
  cancelSuggest()
  void applySuggestion(text, true)
}

async function submit() {
  attemptedSubmit.value = true
  const pid = props.projectId
  if (!pid || !canSubmit.value) return
  const myGeneration = generation
  submitting.value = true
  submitError.value = null
  try {
    const created = await projectStore.createGroup(pid, {
      name: name.value.trim(), title: title.value.trim(),
      ...(baseState.value === 'ready' && workBaseRef.value ? { workBaseRef: workBaseRef.value } : {}),
    })
    if (myGeneration !== generation) return
    emit('created', created)
  } catch (err) {
    if (myGeneration !== generation) return
    submitError.value = failureOf(err, 'gui.designer.file_menu.create_failed')
  } finally {
    if (myGeneration === generation) submitting.value = false
  }
}
</script>

<style scoped>
.dfm-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 20px 24px 0;
}

.dfm-title {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  color: var(--fg2-text);
}

.dfm-alert {
  margin: 16px 0 0;
}

.dfm-form {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 16px 0 4px;
}

.dfm-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.dfm-label {
  font-size: 12px;
  font-weight: 650;
  color: var(--fg2-muted);
}

.dfm-id-row {
  display: flex;
  gap: 8px;
  align-items: center;
}

.dfm-id-row > :first-child {
  flex: 1;
  min-width: 0;
}

.dfm-optional {
  margin-left: 3px;
  font-weight: 450;
  color: var(--fg2-muted-2, var(--fg2-muted));
}

.dfm-branch-row {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}

.dfm-branch-control {
  flex: 1;
  min-width: 0;
}

.dfm-field-error {
  margin: 0;
  font-size: 11px;
  color: var(--fg2-status-danger-fg);
}

.dfm-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 16px 24px 20px;
}
</style>
