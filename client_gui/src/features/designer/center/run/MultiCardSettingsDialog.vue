<template>
  <!-- Edit common settings of a multi-selection — Run · Review · Instruction AI, Time limit, Restart · Review count. A field left at — keeps
       each card's own value; [적용] writes the others to every selected card. Labels, values and buttons only. -->
  <ModalShell
    :open="dialog !== null"
    size="sm"
    :close-on-escape="!running"
    :aria-label="t('gui.designer.center.card_menu.multi_settings.title')"
    @close="emit('close')"
  >
    <template #header="{ titleId }">
      <div class="multi-settings-header">
        <h2 :id="titleId" class="multi-settings-title" data-test="multi-settings-title">{{ t('gui.designer.center.card_menu.multi_settings.title') }}</h2>
      </div>
    </template>
    <template #default="{ descriptionId }">
      <div v-if="dialog" :id="descriptionId" class="multi-settings-body" data-test="multi-settings" :aria-busy="running ? 'true' : undefined">
        <label v-for="row in rows" :key="row.field" class="multi-settings-row">
          <span>{{ t(`gui.designer.center.card_menu.multi_settings.${row.field}`) }}</span>
          <select v-model="picked[row.field]" :disabled="running" :data-test="`multi-settings-${row.field}`">
            <option :value="KEEP">{{ t('gui.designer.center.card_menu.multi_settings.keep') }}</option>
            <option v-for="option in row.options" :key="option.value" :value="option.value">{{ option.label }}</option>
          </select>
        </label>
      </div>
    </template>
    <template #footer>
      <div class="multi-settings-actions">
        <Button variant="secondary" :disabled="running" data-test="multi-settings-cancel" @click="emit('close')">
          {{ t('gui.designer.center.card_menu.multi_settings.cancel') }}
        </Button>
        <Button variant="primary" :loading="running" data-test="multi-settings-apply" @click="apply">
          {{ t('gui.designer.center.card_menu.multi_settings.apply') }}
        </Button>
      </div>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
// Input: the session's window (designerCenterSession `multiSettings`) and the project whose AI choices it offers.
// Output: `apply` (only the fields chosen) and `close`. Reads the project's AI choices; writes nothing itself.
import { computed, reactive, ref, watch, type DeepReadonly } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../../../components/ui/Button.vue'
import ModalShell from '../../../../components/ui/ModalShell.vue'
import { settingsChoicesRead, type SettingsChoices } from '@/features/document'
import {
  MULTI_CARD_SETTINGS_FIELDS,
  type MultiCardSettingsDialog,
  type MultiCardSettingsField,
  type MultiCardSettingsValues,
} from '../centerSessionTypes'

const props = defineProps<{
  dialog: DeepReadonly<MultiCardSettingsDialog> | null
  projectId: string | null
}>()

const emit = defineEmits<{ apply: [values: MultiCardSettingsValues]; close: [] }>()

const { t } = useI18n()

const KEEP = '__keep'
const DEFAULT = '__default'
const S = 'gui.inspector.settings'
/** Time limit choices in minutes (the card setting's 30 min to 4 h). */
const MINUTES = [30, 60, 120, 180, 240]
const AI_DEFAULT_KEYS: Readonly<Record<string, string>> = {
  run_ai: `${S}.option.run_default`, review_ai: `${S}.option.review_default`, instruction_ai: `${S}.option.instruction_default`,
}

const running = computed(() => props.dialog?.running === true)
const choices = ref<SettingsChoices | null>(null)
const picked = reactive<Record<MultiCardSettingsField, string>>(
  Object.fromEntries(MULTI_CARD_SETTINGS_FIELDS.map((field) => [field, KEEP])) as Record<MultiCardSettingsField, string>,
)

// A new window starts with every field kept and reads the project's AI choices again.
watch(() => props.dialog?.seq, (seq) => {
  for (const field of MULTI_CARD_SETTINGS_FIELDS) picked[field] = KEEP
  if (seq === undefined || !props.projectId) return
  const projectId = props.projectId
  void settingsChoicesRead(projectId).then((read) => {
    if (props.dialog?.seq === seq) choices.value = read
  }, () => {})
}, { immediate: true })

const countLabel = (field: 'restart' | 'review_count', count: number) =>
  count === -1 ? t(`${S}.count.${field === 'restart' ? 'until_done' : 'until_pass'}`) : count === 0 ? t(`${S}.count.none`) : t(`${S}.count.times`, { n: count })

const rows = computed(() => MULTI_CARD_SETTINGS_FIELDS.map((field) => {
  let options: { value: string; label: string }[]
  if (field === 'run_ai' || field === 'review_ai' || field === 'instruction_ai') {
    options = [{ value: DEFAULT, label: t(AI_DEFAULT_KEYS[field]) }, ...(choices.value?.providers ?? []).map((provider) => ({ value: provider.id, label: provider.name }))]
  } else if (field === 'time_limit_sec') {
    options = MINUTES.map((n) => ({ value: String(n * 60), label: t(`${S}.option.minutes`, { n }) }))
  } else {
    options = (choices.value?.reviewCounts ?? []).map((count) => ({ value: String(count), label: countLabel(field, count) }))
  }
  return { field, options }
}))

function apply() {
  const values: MultiCardSettingsValues = {}
  for (const field of MULTI_CARD_SETTINGS_FIELDS) {
    const value = picked[field]
    if (value === KEEP) continue
    if (field === 'run_ai' || field === 'review_ai' || field === 'instruction_ai') values[field] = value === DEFAULT ? null : value
    else values[field] = Number(value)
  }
  emit('apply', values)
}
</script>

<style scoped>
.multi-settings-header {
  padding: 20px 24px 0;
}

.multi-settings-title {
  margin: 0;
  color: var(--fg2-text);
  font-size: 16px;
  font-weight: 650;
}

.multi-settings-body {
  display: grid;
  gap: 8px;
  padding: 12px 0;
  color: var(--fg2-text);
  font-size: 13px;
}

.multi-settings-row {
  display: grid;
  grid-template-columns: 8rem 1fr;
  align-items: center;
  gap: 8px;
}

.multi-settings-row select {
  padding: 4px 6px;
  border: 1px solid var(--fg2-field-line, var(--fg2-border, #c8c8c8));
  border-radius: 6px;
  background: var(--fg2-field, var(--fg2-surface, transparent));
  color: inherit;
  font: inherit;
}

.multi-settings-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

/* FlowGate theme (theme.css). */
:where(:root[data-flowgate-theme]) .multi-settings-row select { border-radius: 8px; }
</style>
