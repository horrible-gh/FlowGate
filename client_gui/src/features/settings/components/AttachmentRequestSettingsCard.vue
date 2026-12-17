<template>
  <!-- limits of AI attachment upload requests. System: the defaults every project inherits.
       Project: an optional override per item — an empty field inherits the system value (shown as its placeholder).
       The server clamps everything to its safety ceilings and validates again; these limits apply to AI requests only
       (a person's own upload keeps its fixed limits). -->
  <div class="fgs-sec" data-card="attachment-requests">
    <div class="fgs-sec-head">
      <h3>{{ t('gui.attachment_request.settings.title') }}</h3>
      <!-- the system card (on System › General) carries no description; a project's card inside it keeps its hint. -->
      <div v-if="scope === 'project'" class="meta">{{ t('gui.attachment_request.settings.project_hint') }}</div>
      <span v-if="opened || embedded" class="fgs-autosave" :class="auto.state.value" data-testid="ar-settings-autosave"><span class="fgs-dot" />{{ auto.label.value }}</span>
      <button
        v-if="!embedded"
        type="button"
        class="fgs-link"
        :aria-expanded="opened"
        data-testid="ar-settings-toggle"
        @click="toggle"
      >{{ opened ? t('gui.attachment_request.settings.collapse') : t('gui.attachment_request.settings.expand') }}</button>
    </div>
    <div v-if="opened || embedded" class="fgs-rows ar-rows">
      <div v-if="loading" class="fgs-row"><span class="fgs-muted">{{ t('gui.common.loading') }}</span></div>
      <div v-else-if="loadError" class="fgs-row">
        <span class="fgs-error" role="alert" data-testid="ar-settings-load-error">{{ loadError }}</span>
        <button type="button" class="fgs-btn" @click="load">{{ t('gui.common.retry') }}</button>
      </div>
      <template v-else>
        <!-- one AutoSettingRow per item, no save button. A number or the extension list is saved when its field is
             left or Enter is pressed (that item alone); a value breaking a rule is not saved and the rule shows on its line.
             ↺ — system: back to the default; project: back to inheritance. -->
        <AutoSettingRow
          v-for="field in FIELDS"
          :key="field.key"
          v-bind="numberRow(field)"
          :data-field="field.key"
          @commit="(value) => commitField(field.key, value)"
        />
        <AutoSettingRow v-bind="extensionsRow()" data-field="blocked_extensions" @commit="commitExtensions" />
        <div v-if="scope === 'project'" class="fgs-row sub ar-actions" data-field="project-actions">
          <!-- "No blockers" and "Inherit all" save at once. -->
          <label class="fgs-muted">
            <input
              type="checkbox"
              :checked="noBlock"
              :disabled="busy"
              data-testid="ar-settings-no-block"
              @change="toggleNoBlock(($event.target as HTMLInputElement).checked)"
            />
            {{ t('gui.attachment_request.settings.no_block') }}
          </label>
          <button
            type="button"
            class="fgs-btn"
            :disabled="busy || !hasOverrides"
            data-testid="ar-settings-inherit-all"
            @click="inheritAll"
          >{{ t('gui.attachment_request.settings.inherit_all') }}</button>
          <span v-if="actionProblem" class="fgs-error" role="alert" data-testid="ar-settings-error">{{ actionProblem }}</span>
        </div>
        <!-- System only: a project's optional overrides (an empty item inherits the values above). -->
        <!-- its select (or read error) starts in the same control column as the AutoSettingRow lines above. -->
        <div v-if="scope === 'system'" class="fgs-row" data-field="project-overrides">
          <div class="fgs-row-label">
            <label :for="`ar-${scope}-project`">{{ t('gui.attachment_request.settings.project_overrides') }}</label>
            <small>{{ t('gui.attachment_request.settings.project_hint') }}</small>
          </div>
          <div class="fgs-row-ctrl ar-pick">
            <span class="ar-pick-col">
              <span v-if="projectsError" class="fgs-error" data-testid="ar-settings-projects-error">{{ projectsError }}</span>
              <select
                v-else
                :id="`ar-${scope}-project`"
                v-model="projectChoice"
                class="fgs-input"
                data-testid="ar-settings-project"
              >
                <option value="">{{ t('gui.attachment_request.settings.choose_project') }}</option>
                <option v-for="p in projects" :key="p.project_id" :value="p.project_id">{{ p.project_name }}</option>
              </select>
            </span>
          </div>
        </div>
      </template>
    </div>
    <AttachmentRequestSettingsCard
      v-if="scope === 'system' && opened && projectChoice"
      :key="projectChoice"
      scope="project"
      :project-id="projectChoice"
      embedded
    />
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  attachmentRequestProjectSettings,
  attachmentRequestSaveProjectSettings,
  attachmentRequestSaveSystemSettings,
  attachmentRequestSystemSettings,
  type AttachmentRequestBounds,
  type AttachmentRequestLimits,
} from '@/features/document/api/attachmentRequests'
import { listAllProjects } from '../api'
import type { ProjectRow } from '../types'
import AutoSettingRow, { type SettingUnit } from './AutoSettingRow.vue'
import { useAutoSettings } from './useAutoSettings'
import { toProjectRows } from './useProjectList'

const props = defineProps<{
  scope: 'system' | 'project'
  projectId?: string | null
  /** Drawn inside the system card (a project's overrides): always open, no toggle of its own. */
  embedded?: boolean
}>()

const { t } = useI18n()
const auto = useAutoSettings()

const MIB = 1024 * 1024

interface Field {
  readonly key:
    | 'max_file_bytes'
    | 'max_attachments_per_doc'
    | 'max_test_evidence_per_card'
    | 'max_pending_per_target'
    | 'max_requests_per_run'
    | 'max_pending_bytes_per_project'
    | 'max_filename_bytes'
    | 'request_retention_days'
    | 'backup_retention_days'
  readonly unit: 'mb' | 'count' | 'bytes' | 'days'
}

const FIELDS: readonly Field[] = [
  { key: 'max_file_bytes', unit: 'mb' },
  { key: 'max_attachments_per_doc', unit: 'count' },
  { key: 'max_test_evidence_per_card', unit: 'count' },
  { key: 'max_pending_per_target', unit: 'count' },
  { key: 'max_requests_per_run', unit: 'count' },
  { key: 'max_pending_bytes_per_project', unit: 'mb' },
  { key: 'max_filename_bytes', unit: 'bytes' },
  { key: 'request_retention_days', unit: 'days' },
  { key: 'backup_retention_days', unit: 'days' },
]

const EXT = 'blocked_extensions'
/** The line a refused "No blockers" / "Inherit all" is shown on. */
const ACTIONS = 'project_actions'

type Values = AttachmentRequestLimits['values']
const zeroValues = (): Values => ({
  max_file_bytes: 0, max_attachments_per_doc: 0, max_test_evidence_per_card: 0, max_pending_per_target: 0, max_requests_per_run: 0,
  max_pending_bytes_per_project: 0, max_filename_bytes: 0, request_retention_days: 0, backup_retention_days: 0,
  blocked_extensions: [],
})

const bounds = ref<AttachmentRequestBounds>({})
/** System: the values in effect (stored or default). */
const values = ref<Values>(zeroValues())
/** System: what is stored -- a save sends these with one item changed (the server keeps only the given keys). */
const stored = ref<Record<string, unknown>>({})
/** Project: its own values -- a save sends these with one item changed (a key left out inherits). */
const overrides = ref<Record<string, unknown>>({})
/** Project: what an item without a value of its own follows (shown in its empty field). */
const inherited = ref<Values>(zeroValues())
const sources = ref<Record<string, string>>({})
const loading = ref(false)
const loadError = ref('')
/** A save is out or waiting: the project actions wait, the lines keep working (saves run one after another). */
const pending = ref(0)
const busy = computed(() => pending.value > 0)

type RowValue = number | string | boolean
/**
 * Lines whose last commit is still waiting for its save: the line shows that value, and the next input is compared with it
 * rather than with the last answer -- typing the stored value back while an earlier save is out (10 → 3 → 10) is saved
 * too. A line leaves this when its last save ends; then the answer (after a refusal, the stored value) takes over.
 */
const awaiting = ref<Record<string, RowValue>>({})
const awaitingSaves: Record<string, number> = {}
const lineValue = (key: string, answered: RowValue): RowValue => (key in awaiting.value ? awaiting.value[key]! : answered)

const extensionsText = (list: readonly string[]): string => list.join(', ')
const unitOf = (field: Field): SettingUnit =>
  ({ id: field.unit, factor: field.unit === 'mb' ? MIB : 1, label: t(`gui.attachment_request.settings.units.${field.unit}`) })
const toDisplay = (field: Field, value: number): string => String(Math.round(value / unitOf(field).factor))
const fieldName = (key: string) => t(`gui.attachment_request.settings.fields.${key}`)

function rangeText(field: Field): string {
  const b = bounds.value[field.key] ?? {}
  if (typeof b.min !== 'number' || typeof b.max !== 'number') return ''
  return t('gui.attachment_request.settings.range', { min: toDisplay(field, b.min), max: toDisplay(field, b.max) })
}

function hintOf(field: Field): string {
  const range = rangeText(field)
  if (props.scope !== 'project') return range
  const source = t(`gui.attachment_request.settings.source.${sources.value[field.key] ?? 'default'}`)
  return range ? `${range} · ${source}` : source
}

const ownNumber = (key: string): number | '' => {
  const value = overrides.value[key]
  return typeof value === 'number' ? value : ''
}

function numberRow(field: Field) {
  const b = bounds.value[field.key] ?? {}
  const common = {
    name: `ar-${props.scope}-${field.key}`,
    kind: 'number' as const,
    label: fieldName(field.key),
    hint: hintOf(field),
    min: typeof b.min === 'number' ? b.min : null,
    max: typeof b.max === 'number' ? b.max : null,
    units: [unitOf(field)],
    serverProblem: problemOf(field.key),
  }
  if (props.scope === 'project') {
    // An empty field inherits; ↺ is there while the project has a value of its own.
    return {
      ...common,
      modelValue: lineValue(field.key, ownNumber(field.key)),
      defaultValue: '',
      optional: true,
      placeholder: toDisplay(field, inherited.value[field.key]),
      resetLabel: t('gui.attachment_request.settings.reset_inherit'),
    }
  }
  return {
    ...common,
    modelValue: lineValue(field.key, values.value[field.key]),
    defaultValue: typeof b.default === 'number' ? b.default : undefined,
  }
}

/** Project: an empty list of its own blocks nothing ("차단 없음"); a missing key inherits (both show an empty field). */
const noBlock = computed(() => {
  const own = overrides.value[EXT]
  return Array.isArray(own) && own.length === 0
})
const hasOverrides = computed(() => Object.values(overrides.value).some((v) => v !== null && v !== undefined))

function extensionsRow() {
  const common = {
    name: `ar-${props.scope}-${EXT}`,
    kind: 'text' as const,
    label: fieldName(EXT),
    hint: t(props.scope === 'project' ? 'gui.attachment_request.settings.extensions_hint_project' : 'gui.attachment_request.settings.extensions_hint'),
    serverProblem: problemOf(EXT),
  }
  if (props.scope === 'project') {
    const own = overrides.value[EXT]
    return {
      ...common,
      modelValue: lineValue(EXT, Array.isArray(own) ? extensionsText(own.filter((v): v is string => typeof v === 'string')) : ''),
      defaultValue: '',
      // "차단 없음" also shows an empty field, so ↺ follows whether the project has a list of its own.
      changed: Array.isArray(own),
      placeholder: noBlock.value
        ? t('gui.attachment_request.settings.none')
        : extensionsText(inherited.value.blocked_extensions) || t('gui.attachment_request.settings.none'),
      resetLabel: t('gui.attachment_request.settings.reset_inherit'),
    }
  }
  const def = bounds.value[EXT]?.default
  return {
    ...common,
    modelValue: lineValue(EXT, extensionsText(values.value.blocked_extensions)),
    defaultValue: Array.isArray(def) ? extensionsText(def.filter((v): v is string => typeof v === 'string')) : undefined,
    placeholder: 'exe, bat',
  }
}

const parseExtensions = (text: string): string[] =>
  text.split(/[\s,]+/).map((v) => v.trim().replace(/^\./, '').toLowerCase()).filter(Boolean)

function takeSystem(view: Awaited<ReturnType<typeof attachmentRequestSystemSettings>>) {
  bounds.value = view.bounds
  values.value = view.values
  stored.value = { ...view.stored }
}

function takeProject(view: Awaited<ReturnType<typeof attachmentRequestProjectSettings>>) {
  bounds.value = view.bounds
  inherited.value = view.inherited
  sources.value = { ...view.sources }
  overrides.value = { ...view.overrides }
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    if (props.scope === 'system') takeSystem(await attachmentRequestSystemSettings())
    else if (props.projectId) takeProject(await attachmentRequestProjectSettings(props.projectId))
  } catch {
    loadError.value = t('gui.attachment_request.settings.load_failed')
  } finally {
    loading.value = false
  }
}

let queue: Promise<unknown> = Promise.resolve()

/**
 * Saves one change. The server keeps only the keys it is given, so each save sends the current stored values (system) or
 * overrides (project) with this change applied; `change` runs when the save's turn comes, on the latest answer, so two
 * quick saves do not undo each other. `line` is the row a refusal is shown on; `shows` is what each line it changes shows
 * until the save ends (see `awaiting`).
 */
function save(
  line: string,
  change: (current: Record<string, unknown>) => Record<string, unknown>,
  shows: Record<string, RowValue>,
): Promise<boolean> {
  pending.value += 1
  const keys = Object.keys(shows)
  for (const key of keys) awaitingSaves[key] = (awaitingSaves[key] ?? 0) + 1
  awaiting.value = { ...awaiting.value, ...shows }
  const run = queue.then(() => auto.save(line, async () => {
    if (props.scope === 'system') {
      takeSystem(await attachmentRequestSaveSystemSettings(change({ ...stored.value })))
    } else if (props.projectId) {
      takeProject(await attachmentRequestSaveProjectSettings(props.projectId, change({ ...overrides.value })))
    }
  })).finally(() => {
    pending.value -= 1
    const next = { ...awaiting.value }
    for (const key of keys) {
      awaitingSaves[key] = (awaitingSaves[key] ?? 1) - 1
      if (awaitingSaves[key]! > 0) continue
      delete awaitingSaves[key]
      delete next[key]
    }
    awaiting.value = next
  })
  queue = run
  return run
}

/** A key left out is the default (system) or inheritance (project). */
function withValue(current: Record<string, unknown>, key: string, value: unknown): Record<string, unknown> {
  const next = { ...current }
  if (value === null) delete next[key]
  else next[key] = value
  return next
}

function commitField(key: Field['key'], value: number | string | boolean) {
  // Project: an empty field (or ↺) inherits. System: ↺ commits the default; leaving the key out stores the default too.
  const next = typeof value === 'number' ? value : null
  if (props.scope === 'system' && next === null) return
  const def = bounds.value[key]?.default
  const toDefault = props.scope === 'system' && typeof def === 'number' && next === def
  void save(key, (current) => withValue(current, key, toDefault ? null : next), { [key]: value })
}

function commitExtensions(value: number | string | boolean) {
  const text = String(value).trim()
  const list = parseExtensions(text)
  if (props.scope === 'project') {
    // Empty (or ↺) inherits; a list replaces the system one.
    void save(EXT, (current) => withValue(current, EXT, text ? list : null), { [EXT]: value })
  } else {
    void save(EXT, (current) => withValue(current, EXT, list), { [EXT]: value })
  }
}

function toggleNoBlock(checked: boolean) {
  // Checked: an empty list of its own (blocks nothing). Unchecked: back to inheritance. Both show an empty field.
  void save(ACTIONS, (current) => withValue(current, EXT, checked ? [] : null), { [EXT]: '' })
}

function inheritAll() {
  // Every line inherits: each shows an empty field until the answer comes.
  const empty: Record<string, RowValue> = Object.fromEntries([...FIELDS.map((f) => f.key), EXT].map((key) => [key, '']))
  void save(ACTIONS, () => ({}), empty)
}

/** A refused save of the line (the server validates again; its rules are not repeated here). */
function problemOf(line: string): string {
  return auto.problems.value[line] ? t('gui.attachment_request.settings.save_failed') : ''
}

const actionProblem = computed(() => problemOf(ACTIONS))

// Closed until opened: the screens it sits on keep their own reads, and nothing is read for it before that.
const opened = ref(false)
let loadedOnce = false

const projects = ref<ProjectRow[]>([])
const projectsError = ref('')
const projectChoice = ref('')

async function loadProjects() {
  projectsError.value = ''
  try {
    projects.value = (toProjectRows(await listAllProjects()) ?? []).filter((p) => p.is_active)
  } catch {
    projectsError.value = t('gui.attachment_request.settings.projects_failed')
  }
}

function toggle() {
  opened.value = !opened.value
  if (opened.value && !loadedOnce) {
    loadedOnce = true
    void load()
    if (props.scope === 'system') void loadProjects()
  }
}

if (props.embedded) {
  loadedOnce = true
  void load()
}
</script>

<style scoped>
/* the card sets no control column of its own; its lines take the one of the screen it sits on (System › General:
   .general-body, 360px), so they line up with the screen's other lines. The project-overrides line keeps that column
   too: right-aligned like an AutoSettingRow control, its select starting at the column's left edge. */
.ar-pick { flex-wrap: nowrap; max-width: none; }
.ar-pick-col { display: inline-flex; align-items: center; width: var(--asr-ctl, auto); }
.ar-actions { gap: 12px; }
</style>
