<template>
  <!-- the v7 run settings block (0035 insp.js execSettings `Run settings`), common to
       the Investigation · Work cards and the base of the Test settings: a 2 × 2 grid of selects — Execution AI ·
       Restart | Review AI · Review count — and a "Advanced ▾" fold with Run timeout · Review criteria. Display only:
       each field comes in as its value, choices and whether it may change (the feature decides from
       the server; a field with no connection yet is disabled with an empty list and shows `—`), and a
       change leaves as `update:field`. `locked` is the running card (v7 `.set-locked`).
       `layout="scenario"` is the test card's Write scenario block (v7 testSettings
       "Create cases", its TSC mark left out): Create AI | Review AI · Review count, no fold. A field whose change the
       server refused carries its reason: a red ! icon beside the control, the reason its tooltip.
       `labels`: the caller may name an item its own way (the WP card's work AI); the layout,
       the controls and the fold stay the same.
       a field given with `duration` (execution time limit · time per verification) is two boxes — [number][unit ▾] —
       over seconds instead of a select. -->
  <InspectorBlock
    :title="title ?? t(k(layout === 'scenario' ? 'scenario_title' : 'title'))"
    :locked="locked"
    class="inspector-run-settings"
    data-test="inspector-run-settings"
    :data-layout="layout"
    :data-advanced="advancedOpen ? 'open' : 'closed'"
  >
    <template v-if="layout === 'run'" #head>
      <Button size="sm" variant="secondary" :disabled="locked" :aria-expanded="advancedOpen" data-test="inspector-run-settings-advanced" @click="emit('update:advancedOpen', !advancedOpen)">
        {{ t(k('advanced')) }} {{ advancedOpen ? '▴' : '▾' }}
      </Button>
    </template>
    <div class="inspector-run-settings-grid">
      <div v-for="(column, index) in columns" :key="index">
        <InspectorControlRow v-for="name in column" :key="name" :label="labelOf(name)" :hint="fields[name]?.reason ?? null">
          <InspectorDurationInput
            v-if="fields[name]?.duration"
            :model-value="secondsOf(name)"
            :min="fields[name]!.duration!.min"
            :max="fields[name]!.duration!.max"
            :disabled="locked || fields[name]!.disabled === true"
            :label="labelOf(name)"
            :test-id="`inspector-run-settings-${name}`"
            @update:model-value="(seconds: number) => emit('update:field', name, String(seconds))"
          />
          <Select
            v-else
            :model-value="fields[name]?.value ?? ''"
            :options="optionsOf(name)"
            :placeholder="placeholderOf(name)"
            :disabled="locked || !fields[name] || fields[name]!.disabled === true"
            :data-test="`inspector-run-settings-${name}`"
            @update:model-value="(value: string) => emit('update:field', name, value)"
          />
          <InspectorFailureIcon v-if="fields[name]?.failure" :name="t(k('failed'))" :reason="fields[name]!.failure!" :data-field="name" />
        </InspectorControlRow>
      </div>
    </div>
    <div v-if="layout === 'run' && advancedOpen" class="inspector-run-settings-advanced" data-test="inspector-run-settings-advanced-panel">
      <div v-for="name in advancedFields" :key="name" class="inspector-run-settings-card">
        <InspectorControlRow :label="labelOf(name)" :hint="fields[name]?.reason ?? null">
          <InspectorDurationInput
            v-if="fields[name]?.duration"
            :model-value="secondsOf(name)"
            :min="fields[name]!.duration!.min"
            :max="fields[name]!.duration!.max"
            :disabled="locked || fields[name]!.disabled === true"
            :label="labelOf(name)"
            :test-id="`inspector-run-settings-${name}`"
            @update:model-value="(seconds: number) => emit('update:field', name, String(seconds))"
          />
          <Select
            v-else
            :model-value="fields[name]?.value ?? ''"
            :options="optionsOf(name)"
            :placeholder="placeholderOf(name)"
            :disabled="locked || !fields[name] || fields[name]!.disabled === true"
            :data-test="`inspector-run-settings-${name}`"
            @update:model-value="(value: string) => emit('update:field', name, value)"
          />
          <InspectorFailureIcon v-if="fields[name]?.failure" :name="t(k('failed'))" :reason="fields[name]!.failure!" :data-field="name" />
        </InspectorControlRow>
      </div>
    </div>
  </InspectorBlock>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../../../components/ui/Button.vue'
import Select, { type SelectOption } from '../../../../components/ui/Select.vue'
import InspectorBlock from './InspectorBlock.vue'
import InspectorControlRow from './InspectorControlRow.vue'
import InspectorFailureIcon from '../../../../components/inspector/InspectorFailureIcon.vue'
import InspectorDurationInput from './InspectorDurationInput.vue'

export type InspectorRunSettingsField = 'run_ai' | 'restart' | 'review_ai' | 'review_count' | 'time_limit_sec' | 'verify_max_runs' | 'verify_run_sec' | 'review_basis' | 'after_review_exhausted'

export interface InspectorRunSettingsValue {
  /** The shown value ('' = none / the placeholder). */
  readonly value: string
  readonly options: readonly SelectOption[]
  /** The field exists but may not change now (not connected, read only, started …). */
  readonly disabled?: boolean
  /** Why it may not change (hover hint on the label). */
  readonly reason?: string | null
  /** Why the server refused the last change of the field (the tooltip of the ! icon), or null. */
  readonly failure?: string | null
  /**
   * a time setting — drawn as [number][unit ▾] (InspectorDurationInput) instead of a list; its
   * `value` is whole seconds as text ('' = none) and a change leaves as seconds text. [min, max] in seconds.
   */
  readonly duration?: { readonly min: number; readonly max: number }
}

/** A field absent from `fields` is shown disabled and empty (the v7 item stays on screen). */
export type InspectorRunSettingsFields = Partial<Readonly<Record<InspectorRunSettingsField, InspectorRunSettingsValue>>>

/** v7 execSettings: Execution AI · Restart | Review AI · Review count. */
const RUN_COLUMNS: readonly (readonly InspectorRunSettingsField[])[] = [
  ['run_ai', 'restart'],
  ['review_ai', 'review_count'],
]
/** v7 testSettings: Create AI | Review AI · Review count. */
const SCENARIO_COLUMNS: readonly (readonly InspectorRunSettingsField[])[] = [['run_ai'], ['review_ai', 'review_count']]
// the two verification options follow the time limit, and only a card that has them draws them.
const ADVANCED: readonly InspectorRunSettingsField[] = ['time_limit_sec', 'verify_max_runs', 'verify_run_sec', 'review_basis', 'after_review_exhausted']
const OPTIONAL_ADVANCED: readonly InspectorRunSettingsField[] = ['after_review_exhausted', 'verify_max_runs', 'verify_run_sec']
const advancedFields = computed(() => ADVANCED.filter(name => !OPTIONAL_ADVANCED.includes(name) || props.fields[name]))

const props = withDefaults(
  defineProps<{
    fields: InspectorRunSettingsFields
    locked?: boolean
    advancedOpen?: boolean
    layout?: 'run' | 'scenario'
    /** The block's own title (a test card's zone — case writing / test run); absent = the layout's. */
    title?: string
    /** Item names given by the caller instead of the common ones (absent = the common name). */
    labels?: Partial<Readonly<Record<InspectorRunSettingsField, string>>>
    hideMissing?: boolean
  }>(),
  { locked: false, advancedOpen: false, layout: 'run', title: undefined, labels: () => ({}), hideMissing: false },
)

const emit = defineEmits<{ 'update:field': [field: InspectorRunSettingsField, value: string]; 'update:advancedOpen': [open: boolean] }>()

const { t } = useI18n()

const k = (key: string) => `gui.designer.inspector.run_settings.${key}`

const columns = computed(() => (props.layout === 'scenario' ? SCENARIO_COLUMNS : RUN_COLUMNS).map(column => props.hideMissing ? column.filter(name => props.fields[name]) : column))

/** The scenario block's AI writes the scenario (Create AI); a name the caller gives wins. */
function labelOf(name: InspectorRunSettingsField): string {
  const own = props.labels[name]
  if (own) return own
  return t(k(props.layout === 'scenario' && name === 'run_ai' ? 'writer_ai' : name))
}

/** A time setting's seconds (null: none). */
function secondsOf(name: InspectorRunSettingsField): number | null {
  const text = props.fields[name]?.value ?? ''
  return /^[0-9]+$/.test(text) ? Number(text) : null
}

function optionsOf(name: InspectorRunSettingsField): SelectOption[] {
  return [...(props.fields[name]?.options ?? [])]
}

/**
 * A field without a value shows `—`: the item is there, nothing is chosen (or connected) yet. A field whose
 * '' is a choice of its own (an AI's assignee AI / default review AI) shows that choice instead.
 */
function placeholderOf(name: InspectorRunSettingsField): string | undefined {
  const field = props.fields[name]
  if (!field) return '—'
  return field.value === '' && !field.options.some((option) => option.value === '') ? '—' : undefined
}
</script>

<style scoped>
.inspector-run-settings-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 10px;
}

.inspector-run-settings :deep(.ui-select) {
  height: 32px;
  font-size: 12px;
}

.inspector-run-settings-advanced {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px var(--fg2-theme-solid, dashed) var(--fg2-theme-line, #29415d);
}

.inspector-run-settings-card {
  padding: 8px 11px;
  border: 1px solid var(--fg2-line);
  border-radius: 8px;
  background: var(--fg2-side, #0c1c2e);
}

@media (max-width: 560px) {
  .inspector-run-settings-grid,
  .inspector-run-settings-advanced {
    grid-template-columns: minmax(0, 1fr);
  }
}

/* the block is the container (InspectorBlock): one column once it is narrow. */
@container (max-width: 480px) {
  .inspector-run-settings-grid,
  .inspector-run-settings-advanced {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
