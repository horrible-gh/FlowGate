<template>
  <ModalShell :open="open" size="md" @close="onClose">
    <template #header="{ titleId }">
      <div class="dialog-header">
        <h2 :id="titleId" class="dialog-title">
          {{ isEdit ? t('gui.ai.providers.edit_title') : t('gui.ai.providers.add_title') }}
        </h2>
        <!-- Enabled state lives in the title row: the state word, then the switch. -->
        <div class="header-switch">
          <span class="header-switch-state" :class="{ on: form.enabled }">
            {{ form.enabled ? t('gui.ai.providers.connection_on') : t('gui.ai.providers.connection_off') }}
          </span>
          <Toggle v-model="form.enabled" :aria-label="t('gui.ai.providers.field_enabled')" :disabled="saving" />
        </div>
      </div>
    </template>

    <!-- Body order: Name → Execution method → Model configuration → Command. -->
    <div class="dialog-form">
      <div v-if="saveError" class="form-error" role="alert">{{ saveError }}</div>
      <div v-if="validationMessages.length" class="form-error" role="alert">
        <div v-for="message in validationMessages" :key="message">{{ message }}</div>
      </div>
      <div v-if="composeNotice" class="form-error" role="alert">{{ composeNotice }}</div>

      <div class="form-group">
        <div class="label-row">
          <label class="form-label" for="provider-name">{{ t('gui.ai.providers.field_name') }} *</label>
          <span class="label-spacer" />
          <button v-if="showNameReset" type="button" class="link-btn" :disabled="saving" @click="resetName">
            {{ t('gui.ai.providers.name_auto_reset') }}
          </button>
        </div>
        <!-- data-modal-autofocus: the title-row switch is the first focusable, but opening starts on the name. -->
        <Input
          id="provider-name"
          v-model="form.name"
          data-modal-autofocus
          :disabled="saving"
          :invalid="!!nameError"
          :aria-describedby="nameError ? 'provider-name-error' : undefined"
          @update:model-value="onNameChange"
        />
        <small v-if="nameError" id="provider-name-error" class="field-hint text-warn" role="alert">
          {{ nameError }}
        </small>
      </div>

      <!-- Owner: only when adding, and only when more than one list can take the new AI -->
      <div v-if="!isEdit && ownerChoices.length > 1" class="form-group">
        <span class="form-label">{{ t('gui.ai.owned.field_owner') }}</span>
        <div class="segmented" role="radiogroup" :aria-label="t('gui.ai.owned.field_owner')">
          <button
            v-for="choice in ownerChoices"
            :key="choice"
            type="button"
            role="radio"
            :aria-checked="selectedOwner === choice"
            :class="{ on: selectedOwner === choice }"
            :disabled="saving"
            @click="selectedOwner = choice"
          >
            {{ t(`gui.ai.owned.owner_${choice}`) }}
          </button>
        </div>
      </div>

      <!-- Execution method takes the full row; a remote CLI / remote API splits it with the target Agent. -->
      <div class="form-row">
        <div class="form-group" :class="{ 'span-all': !isRemote }">
          <div class="label-row">
            <label class="form-label" for="provider-exec">{{ t('gui.ai.providers.field_exec_type') }}</label>
          </div>
          <Select
            id="provider-exec"
            :model-value="execValue"
            :options="execOptions"
            :disabled="saving"
            @update:model-value="onExecChange"
          />
        </div>
        <div
          v-if="form.exec_type === 'cli' || isRemote"
          class="form-group"
          :class="{ ghost: !isRemote }"
          :aria-hidden="isRemote ? undefined : 'true'"
        >
          <div class="label-row">
            <label class="form-label" for="provider-agent">{{ t('gui.ai.providers.field_target_agent') }} *</label>
            <span class="label-spacer" />
            <button v-if="isRemote" type="button" class="link-btn" :disabled="saving" data-testid="provider-agent-register" @click="registerOpen = true">
              {{ t('gui.agent_screen.register') }}
            </button>
          </div>
          <Select
            id="provider-agent"
            v-model="form.target_agent_id"
            :options="agentOptions"
            placeholder=" "
            :disabled="saving || !isRemote || agentsState !== 'ready'"
            :invalid="isRemote && agentMissing"
          />
          <small v-if="isRemote && agentNote" class="field-hint text-warn" role="alert">{{ agentNote }}</small>
        </div>
      </div>

      <template v-if="form.exec_type === 'cli'">
        <!-- Model configuration: Type on the first line, Version · Model · Reasoning effort on the second. -->
        <section class="model-group" role="group" aria-labelledby="provider-model-group">
          <h3 id="provider-model-group" class="group-title">{{ t('gui.ai.providers.group_model') }}</h3>
          <div class="form-group">
            <label class="form-label" for="provider-kind">{{ t('gui.ai.providers.field_kind') }}</label>
            <Select
              id="provider-kind"
              :model-value="uiKind"
              :options="cliKindOptions"
              :disabled="saving || preparing"
              @update:model-value="onKindChange"
            />
          </div>
          <div v-if="entry" class="model-row">
            <div class="form-group">
              <label class="form-label" for="provider-version">{{ t('gui.ai.providers.field_version') }}</label>
              <Combobox
                id="provider-version"
                :model-value="selection.version"
                :invalid="composeInvalid.includes('version')"
                :options="entry.versions.map(plainOption)"
                maxlength="64"
                :disabled="saving"
                @update:model-value="setSelection('version', $event)"
              />
              <small v-if="formatError('version')" id="provider-version-error" class="field-hint text-warn" role="alert">
                {{ formatError('version') }}
              </small>
            </div>
            <div class="form-group">
              <label class="form-label" for="provider-model-name">{{ t('gui.ai.providers.field_model') }}</label>
              <Combobox
                id="provider-model-name"
                :model-value="selection.model"
                :invalid="composeInvalid.includes('model')"
                :options="entry.models.map(plainOption)"
                maxlength="64"
                :disabled="saving"
                @update:model-value="setSelection('model', $event)"
              />
              <small v-if="formatError('model')" id="provider-model-name-error" class="field-hint text-warn" role="alert">
                {{ formatError('model') }}
              </small>
            </div>
            <div class="form-group">
              <label class="form-label" for="provider-effort">{{ t('gui.ai.providers.field_effort') }}</label>
              <Combobox
                id="provider-effort"
                :model-value="selection.effort"
                :invalid="composeInvalid.includes('effort')"
                :options="entry.efforts.map(plainOption)"
                maxlength="64"
                :disabled="saving"
                @update:model-value="setSelection('effort', $event)"
              />
              <small v-if="formatError('effort')" id="provider-effort-error" class="field-hint text-warn" role="alert">
                {{ formatError('effort') }}
              </small>
            </div>
          </div>
        </section>

        <!-- Command: the one-line preview is always shown; Edit manually opens the editor below it
             (Custom keeps the editor open). The two conditions are separate on purpose. -->
        <div class="form-group command-block">
          <div class="label-row">
            <span id="provider-command-preview-label" class="form-label">{{ t('gui.ai.providers.command_preview') }}</span>
            <span class="command-chip" :class="{ edited: !isCustom && !commandAuto }">{{ commandChip }}</span>
            <span class="label-spacer" />
            <button v-if="showCommandReset" type="button" class="link-btn" :disabled="saving" @click="resetCommand">
              {{ t('gui.ai.providers.command_reset') }}
            </button>
            <button
              v-if="!isCustom"
              type="button"
              class="link-btn command-edit-btn"
              :aria-expanded="commandVisible"
              :disabled="saving"
              @click="showCommand = !showCommand"
            >
              {{ showCommand ? t('gui.ai.providers.command_edit_close') : t('gui.ai.providers.command_edit') }}
            </button>
          </div>
          <div
            class="command-preview"
            role="textbox"
            aria-readonly="true"
            aria-labelledby="provider-command-preview-label"
            :title="form.cli_command"
          >{{ form.cli_command || '—' }}</div>
          <div v-if="commandVisible" class="command-editor">
            <div v-if="entry" class="form-group">
              <label class="form-label" for="provider-executable">{{ t('gui.ai.providers.field_executable') }}</label>
              <Input
                id="provider-executable"
                class="mono"
                :model-value="selection.executable"
                :disabled="saving"
                :invalid="composeState === 'invalid_executable'"
                :aria-describedby="executableError ? 'provider-executable-error' : undefined"
                @update:model-value="setExecutable"
              />
              <small v-if="executableError" id="provider-executable-error" class="field-hint text-warn" role="alert">
                {{ executableError }}
              </small>
            </div>
            <div class="form-group">
              <label class="form-label" for="provider-command">{{ t('gui.ai.providers.field_command') }}</label>
              <textarea
                id="provider-command"
                v-model="form.cli_command"
                class="command-input"
                spellcheck="false"
                :disabled="saving"
                @input="onCommandInput"
              />
            </div>
          </div>
        </div>
      </template>

      <!-- API: pick the service, and the base URL and model are filled for it; Manual entry takes
           any OpenAI-compatible endpoint. Gemini and Manual entry are both stored as kind custom. -->
      <template v-else>
        <section class="model-group" role="group" aria-labelledby="provider-model-group">
          <h3 id="provider-model-group" class="group-title">{{ t('gui.ai.providers.group_model') }}</h3>
          <div class="form-group">
            <label class="form-label" for="provider-api-service">{{ t('gui.ai.providers.field_api_service') }}</label>
            <Select
              id="provider-api-service"
              :model-value="apiServiceId"
              :options="apiServiceOptions"
              :disabled="saving"
              @update:model-value="onApiServiceChange"
            />
          </div>
          <div class="form-group">
            <label class="form-label" for="provider-model">{{ t('gui.ai.providers.field_api_model') }} *</label>
            <Combobox
              id="provider-model"
              v-model="form.api_model"
              :options="currentApiService.models.map(plainOption)"
              @update:model-value="markApiTouched('api_model')"
              :maxlength="FIELD_MAX.api_model"
              :disabled="saving"
            />
          </div>
        </section>
        <div class="form-group">
          <label class="form-label" for="provider-base-url">
            {{ t('gui.ai.providers.field_api_base_url') }}<template v-if="form.kind === CUSTOM"> *</template>
          </label>
          <Input
            id="provider-base-url"
            v-model="form.api_base_url"
            class="mono"
            :placeholder="currentApiService.baseUrl || 'https://'"
            :disabled="saving"
            @update:model-value="markApiTouched('api_base_url')"
          />
        </div>
        <div class="form-group">
          <label class="form-label" for="provider-api-key">
            {{ t('gui.ai.providers.field_api_key') }}
            <span v-if="form.api_key_set" class="key-hint">({{ t('gui.ai.providers.key_configured') }})</span>
            <!-- A key typed into a new connection clears the "needed" hint. -->
            <template v-else-if="!form.api_key.trim()"> *</template>
          </label>
          <Input
            id="provider-api-key"
            v-model="form.api_key"
            type="password"
            :disabled="saving || clearApiKey"
            @update:model-value="markApiTouched('api_key')"
          />
          <label v-if="form.api_key_set" class="field-hint">
            <input v-model="clearApiKey" type="checkbox" :disabled="saving" />
            {{ t('gui.ai.providers.clear_api_key') }}
          </label>
        </div>
      </template>
    </div>

    <!-- Registering in place: the Agent screen's own dialog opens above this one. -->
    <AgentRegistration v-if="registerOpen" register-only :personal="effectiveOwner !== 'system'" @closed="onRegistrationClosed" />

    <template #footer>
      <div class="dialog-actions">
        <Button variant="secondary" :disabled="saving" @click="onClose">
          {{ t('gui.common.cancel') }}
        </Button>
        <Button variant="primary" :loading="saving" :disabled="!isValid" @click="onSave">
          {{ t('gui.common.save') }}
        </Button>
      </div>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import Combobox from '@/components/ui/Combobox.vue'
import Input from '@/components/ui/Input.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import Select from '@/components/ui/Select.vue'
import Toggle from '@/components/ui/Toggle.vue'
import { agentState } from '@/features/settings/agentState'
import { listPersonalAgents, listSystemAgents } from '@/features/settings/api'
import type { SystemAgent } from '@/features/settings/types'
import { AiRequestError, composeCliPreset, fetchCliModelCatalog, parseCliPreset } from '../api'
import type { AiOwnerScope, CliModelCatalog, ExecLocation, ProviderExecType, ProviderItem } from '../types'
import { API_SERVICES, apiService, detectApiService, type ApiServiceId } from './apiPresets'
import { EXEC_LOCATIONS, EXEC_TYPES, isModePickable } from './providerDisplay'
import { FIELD_MAX, KINDS, validateProvider } from './providerValidation'

const props = withDefaults(defineProps<{
  open: boolean
  provider: ProviderItem | null
  // Whose list the AI belongs to; ownerChoices lists what an add may pick (admin: both).
  owner?: AiOwnerScope
  ownerChoices?: AiOwnerScope[]
  saving?: boolean
  existingProvidersByOwner?: Record<AiOwnerScope, ProviderItem[]>
  saveError?: string
  nameSaveError?: string
}>(), {
  owner: 'user',
  ownerChoices: () => ['user'],
  existingProvidersByOwner: () => ({ system: [], user: [] }),
})

const emit = defineEmits<{
  close: []
  save: [item: ProviderItem, owner: AiOwnerScope]
  nameChange: []
}>()

const { t } = useI18n()
const AgentRegistration = defineAsyncComponent(() => import('@/features/settings/views/SystemAgentSettingsView.vue'))

const CUSTOM = 'custom'
const nameTouched = ref(false)
const clearApiKey = ref(false)

const isEdit = computed(() => !!props.provider?.id)

interface FormState {
  id: string
  name: string
  exec_type: ProviderExecType
  exec_location: ExecLocation
  // The kind that is saved. It stays the stored kind (copilot, a hand-edited claude, ...) while the
  // screen shows such a connection as Custom, so opening and saving never changes how it runs.
  kind: string
  enabled: boolean
  cli_command: string
  api_base_url: string
  api_model: string
  api_key: string
  api_key_set: boolean
  target_agent_id: string
}

function emptyForm(): FormState {
  return {
    id: '', name: '', exec_type: 'cli', exec_location: 'local', kind: CUSTOM, enabled: true,
    cli_command: '', api_base_url: '', api_model: '', api_key: '', api_key_set: false, target_agent_id: '',
  }
}

const form = ref<FormState>(emptyForm())
const selectedOwner = ref<AiOwnerScope>(props.owner)

// ── Model catalog and composition (server: GET cli-model-catalog, POST cli-preset-compose/-parse) ──
// The lists, the command templates and the connection names all come from the server; nothing
// about a CLI's flags or model ids is written in this screen.
interface Selection { version: string; model: string; effort: string; executable: string }

const catalog = ref<CliModelCatalog>({})
const catalogState = ref<'idle' | 'loading' | 'ready' | 'failed'>('idle')
const uiKind = ref<string>(CUSTOM)
const selection = ref<Selection>({ version: '', model: '', effort: '', executable: '' })
const nameAuto = ref(false)
const commandAuto = ref(false)
const showCommand = ref(false)
const composed = ref<{ name: string; cli_command: string } | null>(null)
const composeState = ref<'idle' | 'pending' | 'failed' | 'invalid_executable' | 'invalid_format'>('idle')
const composeInvalid = ref<string[]>([])
const preparing = ref(false)
// Gemini only: a saved --print-timeout is carried over when the selection is composed again.
let timeoutSeconds: number | undefined
let openSeq = 0
let composeSeq = 0
let executableTimer: ReturnType<typeof setTimeout> | null = null

const entry = computed(() => (form.value.exec_type === 'cli' ? catalog.value[uiKind.value] ?? null : null))
const isCustom = computed(() => !entry.value)
const commandVisible = computed(() => isCustom.value || showCommand.value)

const kindLabel = (kind: string) => kind.charAt(0).toUpperCase() + kind.slice(1)
const plainOption = (value: string) => ({ value, label: value })

const cliKindOptions = computed(() => [
  ...Object.keys(catalog.value).map((value) => ({ value, label: kindLabel(value) })),
  { value: CUSTOM, label: t('gui.ai.providers.kind_custom') },
])
// ── API service: fills kind, base URL and model; the stored row has no "service" field ──
const apiServiceId = ref<ApiServiceId>('claude')
const apiNameAuto = ref(false)
const currentApiService = computed(() => apiService(apiServiceId.value))
const apiServiceOptions = computed(() => API_SERVICES.map((service) => ({
  value: service.id,
  label: service.id === 'custom' ? t('gui.ai.providers.api_service_custom') : service.label,
})))

const trimUrl = (value: string) => value.trim().replace(/\/+$/, '')
// Manual entry gets a neutral auto name, so switching from Gemini does not leave "Gemini API" behind.
const apiAutoName = (id: ApiServiceId) => (id === 'custom' ? 'Custom API' : `${apiService(id).label.split(' ')[0]} API`)

// Switching the service replaces only what still holds the previous service's values, so a
// typed model, URL or name is never overwritten.
function applyApiService(id: ApiServiceId) {
  const previous = currentApiService.value
  const next = apiService(id)
  apiServiceId.value = id
  form.value.kind = next.kind
  const url = trimUrl(form.value.api_base_url)
  if (!url || url === trimUrl(previous.baseUrl)) form.value.api_base_url = next.baseUrl
  const model = form.value.api_model.trim()
  if (!model || model === previous.defaultModel || previous.models.includes(model)) form.value.api_model = next.defaultModel
  if ((!isEdit.value && !nameTouched.value) || apiNameAuto.value || !form.value.name.trim()) {
    const name = apiAutoName(id)
    if (name) {
      form.value.name = name
      apiNameAuto.value = true
    }
  }
}

// a required API field is reported only after it was edited, so switching to API does not
// open with red errors for fields nobody filled yet (saving stays blocked until they are valid).
const apiTouched = ref<Record<string, boolean>>({})
function markApiTouched(field: string) {
  if (!apiTouched.value[field]) apiTouched.value = { ...apiTouched.value, [field]: true }
}
const API_REQUIRED_REASONS = new Set(['required_for_api', 'required_for_custom'])

function onApiServiceChange(id: string) {
  if (id === apiServiceId.value || !API_SERVICES.some((service) => service.id === id)) return
  applyApiService(id as ApiServiceId)
}

// The CLI kind a connection had picks the matching API service when it is switched to API.
function apiServiceForCliKind(kind: string): ApiServiceId {
  if (kind === 'codex') return 'openai'
  if (kind === 'gemini') return 'gemini'
  if (kind === CUSTOM) return 'custom'
  return 'claude'
}

async function loadCatalog() {
  if (catalogState.value === 'ready') return
  catalogState.value = 'loading'
  try {
    catalog.value = await fetchCliModelCatalog()
    catalogState.value = 'ready'
  } catch {
    catalog.value = {}
    catalogState.value = 'failed'
  }
}

function clearExecutableTimer() {
  if (executableTimer) clearTimeout(executableTimer)
  executableTimer = null
}

async function compose() {
  clearExecutableTimer()
  if (!entry.value) return
  const seq = ++composeSeq
  composeState.value = 'pending'
  try {
    const result = await composeCliPreset({
      kind: uiKind.value,
      version: selection.value.version,
      model: selection.value.model,
      effort: selection.value.effort,
      executable: selection.value.executable.trim(),
      ...(timeoutSeconds ? { timeout_seconds: timeoutSeconds } : {}),
    })
    if (seq !== composeSeq) return
    composed.value = { name: result.name, cli_command: result.cli_command }
    composeInvalid.value = []
    composeState.value = 'idle'
    if (nameAuto.value) form.value.name = result.name
    if (commandAuto.value) form.value.cli_command = result.cli_command
  } catch (error) {
    if (seq !== composeSeq) return
    composed.value = null
    const fields = error instanceof AiRequestError ? error.fieldErrors : []
    const formatFields = fields.filter((e) => e.reason === 'invalid_format').map((e) => e.field)
    composeInvalid.value = formatFields
    composeState.value = fields.some((e) => e.field === 'executable')
      ? 'invalid_executable'
      : formatFields.length ? 'invalid_format' : 'failed'
  }
}

function dropCompose() {
  composeSeq += 1
  clearExecutableTimer()
  composeState.value = 'idle'
}

// Picking a kind starts from its defaults and turns automatic name and command back on (v7).
function applyKind(kind: string) {
  const next = catalog.value[kind]
  if (!next) return
  const previousDefault = entry.value?.defaults.executable
  const executable = selection.value.executable.trim()
  uiKind.value = kind
  form.value.kind = kind
  selection.value = {
    version: next.defaults.version,
    model: next.defaults.model,
    effort: next.defaults.effort,
    executable: !executable || executable === previousDefault ? next.defaults.executable : executable,
  }
  nameAuto.value = true
  commandAuto.value = true
  void compose()
}

function onKindChange(kind: string) {
  if (kind === uiKind.value) return
  if (kind === CUSTOM || !catalog.value[kind]) {
    dropCompose()
    uiKind.value = CUSTOM
    form.value.kind = CUSTOM
    nameAuto.value = false
    commandAuto.value = false
    return
  }
  applyKind(kind)
}

function setSelection(field: 'version' | 'model' | 'effort', value: string) {
  selection.value = { ...selection.value, [field]: value }
  if (field === 'effort') void compose()
  else scheduleCompose()
}

function setExecutable(value: string) {
  selection.value = { ...selection.value, executable: value }
  scheduleCompose()
}

function scheduleCompose() {
  clearExecutableTimer()
  composeSeq += 1 // a typed character makes any composition in flight stale
  composeState.value = 'pending'
  executableTimer = setTimeout(() => void compose(), 300)
}

const showNameReset = computed(() => form.value.exec_type === 'cli' && !!entry.value && !nameAuto.value && !!composed.value)
const showCommandReset = computed(() => !!entry.value && !commandAuto.value && !!composed.value)
const commandChip = computed(() => {
  if (isCustom.value) return t('gui.ai.providers.command_custom')
  return commandAuto.value ? t('gui.ai.providers.command_auto') : t('gui.ai.providers.command_edited')
})

function resetName() {
  if (!composed.value) return
  nameAuto.value = true
  form.value.name = composed.value.name
  emit('nameChange')
}

function resetCommand() {
  if (!composed.value) return
  commandAuto.value = true
  form.value.cli_command = composed.value.cli_command
}

function onCommandInput() {
  if (entry.value) commandAuto.value = false
}

const GEMINI_TIMEOUT_RE = /--print-timeout\s+(\d+)m(?:\s|$)/
function savedTimeoutSeconds(command: string): number | undefined {
  const minutes = Number(GEMINI_TIMEOUT_RE.exec(command)?.[1])
  return Number.isInteger(minutes) && minutes > 0 ? minutes * 60 : undefined
}

function openAsCustom() {
  uiKind.value = CUSTOM
  nameAuto.value = false
  commandAuto.value = false
}

// Fills the combos from what was saved: a command that is exactly the composed form opens as its
// selection, anything else (copilot, custom, a hand-edited command) opens as Custom and is
// saved as it is.
async function prepare(seq: number, provider: ProviderItem | null) {
  if (form.value.exec_type !== 'cli') return
  preparing.value = true
  try {
    await loadCatalog()
    if (seq !== openSeq) return
    if (!provider) {
      const first = Object.keys(catalog.value)[0]
      if (first) applyKind(first)
      else openAsCustom()
      return
    }
    const command = provider.cli_command ?? ''
    if (!catalog.value[provider.kind] || !command.trim()) { openAsCustom(); return }
    let parsed: Awaited<ReturnType<typeof parseCliPreset>> | null = null
    try {
      parsed = await parseCliPreset(command, provider.kind)
    } catch {
      parsed = null
    }
    if (seq !== openSeq) return
    const picked = parsed?.selection
    if (!picked || !catalog.value[picked.kind]) { openAsCustom(); return }
    uiKind.value = picked.kind
    selection.value = { version: picked.version, model: picked.model, effort: picked.effort, executable: picked.executable }
    timeoutSeconds = savedTimeoutSeconds(command)
    nameAuto.value = false
    commandAuto.value = false
    await compose()
    if (seq !== openSeq || !composed.value) return
    // A name with something added (e.g. "Claude Opus 5.5 (AG)") stays as typed.
    nameAuto.value = composed.value.name === form.value.name
    commandAuto.value = composed.value.cli_command === form.value.cli_command
  } finally {
    if (seq === openSeq) preparing.value = false
  }
}

// Re-filled on every open, so a second add does not start from the first add's values.
watch(
  () => [props.provider, props.open] as const,
  ([p, open]) => {
    const seq = ++openSeq
    dropCompose()
    form.value = p
      ? {
          id: p.id,
          name: p.name,
          exec_type: p.exec_type,
          exec_location: p.exec_location ?? 'local',
          kind: p.kind,
          enabled: p.enabled,
          cli_command: p.cli_command ?? '',
          api_base_url: p.api_base_url ?? '',
          api_model: p.api_model ?? '',
          api_key: '',
          api_key_set: !!p.api_key_set,
          target_agent_id: p.target_agent_id ?? '',
        }
      : emptyForm()
    nameTouched.value = false
    apiTouched.value = {}
    clearApiKey.value = false
    apiServiceId.value = p?.exec_type === 'api' ? detectApiService(p.kind, p.api_base_url) : 'claude'
    apiNameAuto.value = false
    uiKind.value = CUSTOM
    selection.value = { version: '', model: '', effort: '', executable: '' }
    nameAuto.value = false
    commandAuto.value = false
    showCommand.value = false
    composed.value = null
    timeoutSeconds = undefined
    preparing.value = false
    if (open) void prepare(seq, p)
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  openSeq += 1
  dropCompose()
})

// Reopening the dialog (another card, or another add) starts from the owner it was opened for.
watch(() => [props.open, props.owner] as const, () => {
  selectedOwner.value = props.owner
})

// ── Execution mode: local CLI → remote CLI → local API → remote API ──
// every mode can be picked for a system AI and my AI. My AI's local API is called by this
// server toward a public address only (the server refuses an internal one on save); my AI's
// local CLI can be saved but never runs, and the dialog says so.
const EXEC_ORDER = EXEC_TYPES.flatMap((execType) => EXEC_LOCATIONS.map((location) => ({ location, execType })))

// An AI already saved in a mode keeps that entry pickable so editing it does not force a change.
function canPick(location: ExecLocation, execType: ProviderExecType): boolean {
  return isModePickable(location, execType, effectiveOwner.value)
    || (props.provider?.exec_type === execType && (props.provider?.exec_location ?? 'local') === location)
}

const execValue = computed(() => `${form.value.exec_location}_${form.value.exec_type}`)
const execOptions = computed(() => EXEC_ORDER.map(({ location, execType }) => ({
  value: `${location}_${execType}`,
  label: t(`gui.ai.modes.${location}_${execType}`),
  disabled: !canPick(location, execType),
})))

async function onExecChange(value: string) {
  const picked = EXEC_ORDER.find(({ location, execType }) => `${location}_${execType}` === value)
  if (!picked || !canPick(picked.location, picked.execType)) return
  const typeChanged = picked.execType !== form.value.exec_type
  form.value.exec_location = picked.location
  form.value.exec_type = picked.execType
  if (!typeChanged) return
  if (picked.execType === 'api') {
    dropCompose()
    const fromKind = form.value.kind
    apiServiceId.value = 'custom' // nothing of a previous service to keep: fill from scratch
    applyApiService(KINDS.api.includes(fromKind) && fromKind !== CUSTOM ? (fromKind as ApiServiceId) : apiServiceForCliKind(fromKind))
    return
  }
  const seq = openSeq
  await loadCatalog()
  if (seq !== openSeq || form.value.exec_type !== 'cli') return
  if (catalog.value[form.value.kind]) {
    applyKind(form.value.kind)
  } else {
    openAsCustom()
    if (!KINDS.cli.includes(form.value.kind)) form.value.kind = CUSTOM
  }
}

// Remote CLI / remote API: the target Agent comes from the list of whose AI this is (system AI =
// system Agents, my AI = my Agents). Nothing is picked for the user; only an online Agent that runs
// CLI can be chosen, and for remote API it must also report API execution (ai_api).
const isRemote = computed(() => form.value.exec_location === 'remote')
const effectiveOwner = computed(() => (isEdit.value ? props.owner : selectedOwner.value))
const agents = ref<SystemAgent[]>([])
const agentsState = ref<'idle' | 'loading' | 'ready' | 'failed'>('idle')
let agentsRequest = 0

/** `keepPick`: a re-read of the same owner's list, so the picked Agent stays while the list still has it. */
async function loadAgents(keepPick = false) {
  const request = ++agentsRequest
  agentsState.value = 'loading'
  // A new connection never keeps the previous owner's list or pick while the current owner's list is pending.
  if (!isEdit.value && !keepPick) {
    agents.value = []
    form.value.target_agent_id = ''
  }
  try {
    const list = (await (effectiveOwner.value === 'system' ? listSystemAgents() : listPersonalAgents())) ?? []
    if (request !== agentsRequest) return
    agents.value = list.filter((agent) => agent.location === 'remote')
    agentsState.value = 'ready'
    if (!isEdit.value && !agents.value.some((agent) => agent.agent_id === form.value.target_agent_id)) {
      form.value.target_agent_id = ''
    }
  } catch {
    if (request !== agentsRequest) return
    if (!keepPick) agents.value = [] // a failed re-read must not leave a kept pick showing as an empty box
    agentsState.value = 'failed'
  }
}

watch(
  () => [props.open, isRemote.value, effectiveOwner.value] as const,
  ([open, remote]) => {
    if (open && remote) { void loadAgents(); return }
    agentsRequest += 1 // drop any in-flight list so a late response cannot refill a stale pick
    agents.value = []
    agentsState.value = 'idle'
    if (!isEdit.value) form.value.target_agent_id = ''
  },
  { immediate: true },
)

// Remote CLI -> remote API keeps the list but not a pick that cannot make API calls (no ai_api).
watch(() => form.value.exec_type, (execType) => {
  if (execType !== 'api' || !isRemote.value || agentsState.value !== 'ready') return
  const picked = agents.value.find((agent) => agent.agent_id === form.value.target_agent_id)
  if (picked && !picked.effective_capabilities.ai_api) form.value.target_agent_id = ''
})

// A new API connection that moves to an owner who cannot run API goes back to local CLI.
watch(effectiveOwner, () => {
  if (form.value.exec_type === 'api' && !canPick(form.value.exec_location, 'api')) void onExecChange('local_cli')
})

// The registration dialog is gone: everything typed here stays, only the Agent list is read again.
const registerOpen = ref(false)
function onRegistrationClosed() {
  registerOpen.value = false
  if (props.open && isRemote.value) void loadAgents(true)
}
watch(() => props.open, () => { registerOpen.value = false })

// Name only; online/offline is the dot in front of it.
const agentOptions = computed(() => agents.value.map((agent) => {
  const online = agentState(agent) === 'online'
  return {
    value: agent.agent_id,
    label: `${online ? '●' : '○'} ${agent.name}`,
    disabled: !online || !agent.effective_capabilities.ai_cli
      || (form.value.exec_type === 'api' && !agent.effective_capabilities.ai_api),
    muted: !online,
  }
}))

const agentMissing = computed(() => agentsState.value === 'ready' && !!form.value.target_agent_id
  && !agents.value.some((agent) => agent.agent_id === form.value.target_agent_id))

const agentNote = computed(() => {
  if (agentsState.value === 'failed') return t('gui.ai.providers.agent_load_failed')
  if (agentsState.value === 'ready' && !agents.value.length) return t('gui.ai.providers.agent_none')
  if (agentsState.value === 'ready' && form.value.exec_type === 'api'
    && !agents.value.some((agent) => agent.effective_capabilities.ai_api)) return t('gui.ai.providers.agent_no_api')
  if (agentMissing.value) return t('gui.ai.providers.agent_missing')
  return ''
})

const composeNotice = computed(() => {
  if (form.value.exec_type !== 'cli') return ''
  if (catalogState.value === 'failed') return t('gui.ai.providers.catalog_load_failed')
  if (!entry.value) return ''
  // Field errors sit under their field; the top line keeps only those whose field is not on screen.
  if (composeState.value === 'invalid_executable') return executableShown.value ? '' : t('gui.ai.providers.executable_invalid')
  if (composeState.value === 'invalid_format') {
    const onScreen = (['version', 'model', 'effort'] as const).some((field) => formatError(field))
    return onScreen ? '' : t('gui.ai.providers.format_invalid')
  }
  if (composeState.value === 'failed') return t('gui.ai.providers.compose_failed')
  return ''
})

const executableShown = computed(() => commandVisible.value && !!entry.value)
const executableError = computed(() => (
  composeState.value === 'invalid_executable' ? t('gui.ai.providers.executable_invalid') : ''
))
const formatError = (field: 'version' | 'model' | 'effort') => (
  composeInvalid.value.includes(field) ? t('gui.ai.providers.format_invalid') : ''
)

const normalizedName = computed(() => form.value.name.trim())
const duplicateName = computed(() => props.existingProvidersByOwner[isEdit.value ? props.owner : selectedOwner.value].some(
  (provider) => provider.id !== form.value.id && provider.name.trim().toLowerCase() === normalizedName.value.toLowerCase(),
))
const nameError = computed(() => {
  if (nameTouched.value && !normalizedName.value) return t('gui.ai.providers.name_required')
  if (normalizedName.value && duplicateName.value) return t('gui.ai.providers.name_duplicate')
  return props.nameSaveError || ''
})
const fieldIssues = computed(() => validateProvider({
  ...form.value,
  api_key: clearApiKey.value ? '' : form.value.api_key,
  // A key is required only for a connection that never had one; clearing a stored key on
  // purpose stays possible (the list then shows "API 키 설정 필요").
  api_key_set: form.value.api_key_set,
}))
const validationMessages = computed(() => fieldIssues.value.filter(({ field, reason }) => !(
  form.value.exec_type === 'api' && API_REQUIRED_REASONS.has(reason) && !apiTouched.value[field]
)).map(({ field, reason }) => t('settings.ai.saveerr_field', {
  field: t(`settings.ai.field.${field}`),
  reason: t(`settings.ai.reason.${reason}`, { max: FIELD_MAX[field] }),
})))
// A new remote CLI / API can only be saved once the current owner's list arrived (loading/failed/idle block it).
const agentPending = computed(() => isRemote.value && !isEdit.value && agentsState.value !== 'ready')
// While a value is still filled automatically, it must be the composition of the current selection.
const composeBlocked = computed(() => form.value.exec_type === 'cli' && (preparing.value
  || (!!entry.value && (nameAuto.value || commandAuto.value) && composeState.value !== 'idle')))
const isValid = computed(() => fieldIssues.value.length === 0 && !duplicateName.value
  && !agentPending.value && !(isRemote.value && agentMissing.value) && !composeBlocked.value)

function onNameChange() {
  nameTouched.value = true
  apiNameAuto.value = false
  if (entry.value) nameAuto.value = false
  emit('nameChange')
}

function onClose() {
  if (props.saving) return
  emit('close')
}

function onSave() {
  if (props.saving || !isValid.value) return
  emit('save', {
    id: form.value.id || ('prv_' + Math.random().toString(36).substring(2, 9)),
    name: form.value.name.trim(),
    exec_type: form.value.exec_type,
    exec_location: form.value.exec_location,
    kind: form.value.kind,
    enabled: form.value.enabled,
    cli_command: form.value.exec_type === 'cli' ? form.value.cli_command : null,
    api_base_url: form.value.exec_type === 'api' ? form.value.api_base_url.trim() : null,
    api_model: form.value.exec_type === 'api' ? form.value.api_model.trim() : null,
    api_key: clearApiKey.value ? '' : form.value.api_key || null,
    ...(isRemote.value ? { target_agent_id: form.value.target_agent_id } : {}),
  }, isEdit.value ? props.owner : selectedOwner.value)
}
</script>

<style scoped src="./aiProviderEditDialog.css"></style>
