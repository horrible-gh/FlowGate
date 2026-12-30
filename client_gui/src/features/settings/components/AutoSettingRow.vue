<template>
  <div class="fgs-row asr" :data-setting="name">
    <div class="fgs-row-label">
      <label :for="inputId"><slot name="lead" />{{ label }}<span v-if="tag" class="fgs-badge amber asr-tag">{{ tag }}</span></label>
      <small v-if="hint">{{ hint }}</small>
      <small v-if="note" class="asr-note" data-testid="setting-note">{{ note }}<slot name="note-action" /></small>
      <small v-if="problem" class="fgs-error" role="alert" data-testid="setting-problem">{{ problem }}</small>
    </div>
    <div class="fgs-row-ctrl asr-ctrl">
      <span class="asr-slot">
        <button
          v-if="canReset"
          type="button"
          class="fgs-btn ghost sm asr-reset"
          :title="resetTitle"
          :aria-label="resetTitle"
          :disabled="disabled"
          data-testid="setting-reset"
          @click="reset"
        >↺</button>
      </span>
      <span class="asr-group">
      <template v-if="kind === 'number'">
        <input
          :id="inputId"
          v-model="text"
          class="fgs-input asr-num"
          :class="{ bad: !!problem }"
          inputmode="numeric"
          autocomplete="off"
          :placeholder="placeholder"
          :disabled="disabled"
          data-testid="setting-input"
          @keydown.enter.prevent="blurTarget"
          @blur="commitText"
        />
        <select
          v-if="units.length > 1"
          v-model="unitId"
          class="fgs-input asr-unit"
          :aria-label="label"
          :disabled="disabled"
          data-testid="setting-unit"
          @change="changeUnit"
        >
          <option v-for="unit in units" :key="unit.id" :value="unit.id">{{ unit.label }}</option>
        </select>
        <span v-else-if="units.length === 1" class="asr-unit-text">{{ units[0].label }}</span>
      </template>
      <input
        v-else-if="kind === 'text'"
        :id="inputId"
        v-model="text"
        class="fgs-input"
        :class="{ bad: !!problem, wide, 'asr-mid': !wide }"
        :title="wide && text ? text : undefined"
        autocomplete="off"
        spellcheck="false"
        :placeholder="placeholder"
        :disabled="disabled"
        data-testid="setting-input"
        @keydown.enter.prevent="blurTarget"
        @blur="commitText"
      />
      <select
        v-else
        :id="inputId"
        class="fgs-input asr-select"
        :value="String(modelValue)"
        :disabled="disabled"
        data-testid="setting-input"
        @change="commitSelect"
      >
        <option v-for="option in options" :key="String(option.value)" :value="String(option.value)">{{ option.label }}</option>
      </select>
      </span>
      <slot name="action" />
    </div>
  </div>
</template>

<script setup lang="ts">
// One line of an auto-saving settings screen: the value, an optional unit, and a ↺ button
// that is there only while the value differs from its default. Nothing is saved while typing --
// a number or a text is committed when the field is left or Enter is pressed, a selection at
// once. A value that breaks a rule is not committed; the rule is shown under the title.
// Slots: `lead` before the title (a step number), `action` after the value (a button about it).
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

export interface SettingUnit {
  id: string
  label: string
  /** Stored value = shown number × factor. */
  factor: number
}

export interface SettingOption {
  value: string | boolean
  label: string
}

type Value = number | string | boolean

const props = withDefaults(
  defineProps<{
    name: string
    label: string
    kind: 'number' | 'text' | 'select'
    modelValue: Value
    hint?: string
    /** Amber line under the title ("applies after a restart: 8090"). */
    note?: string
    tag?: string
    /** The ↺ button appears while the value differs from this. Omit for no button. */
    defaultValue?: Value
    min?: number | null
    max?: number | null
    units?: SettingUnit[]
    options?: SettingOption[]
    wide?: boolean
    disabled?: boolean
    /** '' = fine; otherwise the message shown instead of committing. Text kind: the only rule. Number kind: checked
     *  first, on the text as typed and the chosen unit id ("06" can be refused before it is read as 6). */
    check?: (text: string, unit: string) => string
    /** A rule the server refused this value for. */
    serverProblem?: string
    /** Number kind with units: choosing another unit shows the same amount in it (512 MB → 0.5 GB)
     *  and saves nothing; a decimal that is a whole stored value is accepted. Off: the shown number
     *  is committed in the chosen unit at once. */
    keepAmount?: boolean
    /** Number or text kind: every input is accepted and, when committed, first put into the value it stands for
     *  (the field then shows that), e.g. 999 → 100. No rule message is shown on such a line. */
    fix?: (text: string) => string
    /** Number kind with units: the unit the stored value is in. The value is shown in that unit (not the largest
     *  whole one), a commit also passes the chosen unit id, and a different unit is a change even for the same
     *  amount (120 minute is not 2 hour). A string modelValue is a stored value that is not a valid amount: it is
     *  shown as it is, and the unit may be one the select does not offer (the field then has no unit chosen). */
    unit?: string
    /** While true the field keeps what was typed even when modelValue changes (a save the parent could not
     *  confirm). When it turns false the field shows modelValue again, also when modelValue did not change
     *  (the server corrected 40 back to the 20 already there). */
    holdInput?: boolean
    /** Shown in an empty field (number and text kinds), e.g. the value an empty field inherits. */
    placeholder?: string
    /** Number kind: an empty field is a value of its own -- a modelValue of '' shows an empty field and
     *  leaving the field empty commits '' (e.g. "inherit"). Off: an empty field breaks the number rule. */
    optional?: boolean
    /** The ↺ button's title in place of "back to the default (…)". */
    resetLabel?: string
    /** Whether the value counts as changed from its default (the ↺ button) when comparing modelValue
     *  with defaultValue cannot tell, e.g. two stored states that show the same empty field. */
    changed?: boolean | null
  }>(),
  {
    hint: '', note: '', tag: '', defaultValue: undefined, min: null, max: null, units: () => [], options: () => [], wide: false, disabled: false,
    check: undefined, serverProblem: '', keepAmount: false, fix: undefined, unit: undefined, holdInput: false,
    placeholder: '', optional: false, resetLabel: '', changed: null,
  },
)

const emit = defineEmits<{ commit: [value: Value, unit?: string] }>()
const { t } = useI18n()

const inputId = computed(() => `setting-${props.name}`)
const text = ref('')
const unitId = ref('')
const localProblem = ref('')
const problem = computed(() => localProblem.value || props.serverProblem)

function unitFor(value: number): SettingUnit | null {
  if (!props.units.length) return null
  // The largest unit that shows the value as a whole number.
  const fitting = [...props.units].sort((a, b) => b.factor - a.factor).find((u) => value !== 0 && value % u.factor === 0)
  return fitting ?? [...props.units].sort((a, b) => a.factor - b.factor)[0]
}

function factor(): number {
  return props.units.find((u) => u.id === unitId.value)?.factor ?? 1
}

/** A stored value in the chosen unit, as the field shows it. */
function amount(value: number): string {
  const shown = value / factor()
  return String(Number.isInteger(shown) ? shown : Math.round(shown * 100) / 100)
}

/** Number kind, optional: the "no value of its own" state (an empty field). */
const isEmpty = (value: Value) => props.kind === 'number' && props.optional && value === ''

function show(value: Value) {
  if (isEmpty(value)) {
    unitId.value = unitFor(0)?.id ?? ''
    text.value = ''
  } else if (props.kind === 'number') {
    unitId.value = props.unit ?? unitFor(Number(value))?.id ?? ''
    text.value = typeof value === 'string' ? value : amount(Number(value))
  } else if (props.kind === 'text') {
    text.value = String(value ?? '')
  }
  localProblem.value = ''
}

show(props.modelValue)
watch([() => props.modelValue, () => props.unit, () => props.holdInput], () => {
  if (!props.holdInput) show(props.modelValue)
})
watch(text, () => {
  // Typing clears a stale message and shows a broken rule right away; saving still waits for blur.
  localProblem.value = text.value.trim() === String(shownValue()) ? '' : problemOf()
})

function shownValue(): string {
  if (props.kind !== 'number' || typeof props.modelValue === 'string') return String(props.modelValue ?? '')
  return amount(Number(props.modelValue))
}

function problemOf(): string {
  if (props.fix) return ''
  const raw = text.value.trim()
  if (props.kind === 'text') return props.check ? props.check(raw, '') : ''
  if (props.optional && raw === '') return ''
  const checked = props.check ? props.check(raw, unitId.value) : ''
  if (checked) return checked
  const value = typedNumber()
  if (value === null) return t('gui.settings.auto.whole_number')
  if (props.max !== null && value > props.max) return t('gui.settings.auto.at_most', { max: Math.floor(props.max / factor()) })
  if (props.min !== null && value < props.min) return t('gui.settings.auto.at_least', { min: Math.ceil(props.min / factor()) })
  return ''
}

function blurTarget(event: Event) {
  (event.target as HTMLElement).blur()
}

/** The typed number as the stored whole value, or null when it is not one. */
function typedNumber(): number | null {
  const raw = text.value.trim()
  if (!props.keepAmount) return /^[0-9]+$/.test(raw) ? Number(raw) * factor() : null
  if (!/^[0-9]+(\.[0-9]+)?$/.test(raw)) return null
  const exact = Number(raw) * factor()
  const whole = Math.round(exact)
  return Math.abs(exact - whole) < 1e-6 ? whole : null
}

function changeUnit() {
  if (!props.keepAmount) return commitText()
  // v-model has already switched the unit: show the saved amount in it, save nothing.
  text.value = shownValue()
  localProblem.value = ''
}

function commitText() {
  if (props.fix) {
    const fixed = props.fix(text.value)
    if (fixed !== text.value) text.value = fixed
  }
  // keepAmount: an amount shown rounded in this unit (500 MB → 0.49 GB) stands for the saved value.
  if (props.keepAmount && props.kind === 'number' && text.value.trim() === shownValue()) {
    localProblem.value = ''
    return
  }
  const found = problemOf()
  localProblem.value = found
  if (found) return
  const raw = text.value.trim()
  const value: Value | null = props.kind !== 'number' ? raw : props.optional && raw === '' ? '' : typedNumber()
  if (value === null) return
  if (value === props.modelValue && (props.unit === undefined || unitId.value === props.unit)) return
  commit(value, unitId.value)
}

/** A line whose parent names the unit is told the unit too; the others get the value alone, as before. */
function commit(value: Value, unit: string) {
  if (props.unit === undefined) emit('commit', value)
  else emit('commit', value, unit)
}

function commitSelect(event: Event) {
  const raw = (event.target as HTMLSelectElement).value
  const option = props.options.find((o) => String(o.value) === raw)
  if (option && option.value !== props.modelValue) emit('commit', option.value)
}

/** The unit the default is shown (and, with `unit`, saved) in. */
const defaultUnit = () => (props.defaultValue === undefined ? '' : unitFor(Number(props.defaultValue))?.id ?? '')

const canReset = computed(() => props.defaultValue !== undefined
  && (props.changed ?? (props.modelValue !== props.defaultValue || (props.unit !== undefined && props.unit !== defaultUnit()))))

function describe(value: Value): string {
  if (props.kind === 'select') return props.options.find((o) => o.value === value)?.label ?? String(value)
  if (isEmpty(value)) return t('gui.settings.auto.empty')
  if (props.kind === 'number') {
    const unit = unitFor(Number(value))
    return unit ? `${Number(value) / unit.factor}${unit.label}` : String(value)
  }
  return value === '' ? t('gui.settings.auto.empty') : String(value)
}

const resetTitle = computed(() =>
  props.defaultValue === undefined ? '' : props.resetLabel || t('gui.settings.auto.reset', { value: describe(props.defaultValue) }))

function reset() {
  if (props.defaultValue !== undefined) commit(props.defaultValue, defaultUnit())
}
</script>

<style scoped>
.asr-ctrl { flex-wrap: nowrap; max-width: none; }
/* Every line of a screen keeps the same control column (the screen sets --asr-ctl), so inputs line up. */
.asr-group { display: inline-flex; align-items: center; gap: 8px; width: var(--asr-ctl, auto); }
.asr-slot { width: 34px; display: inline-flex; justify-content: flex-end; flex: none; }
.asr-reset { min-width: 30px; padding: 5px 0; justify-content: center; font-size: var(--fg2-theme-fs-body, 14px); }
.fgs-row-ctrl .fgs-input.asr-num { width: 96px; text-align: right; }
.fgs-row-ctrl .fgs-input.asr-unit { width: 84px; }
.fgs-row-ctrl .fgs-input.asr-select { width: var(--asr-select, 110px); }
.fgs-row-ctrl .fgs-input.asr-mid { width: 180px; }
.asr-unit-text { width: 84px; color: var(--fg2-theme-muted, #94a8c0); font-size: var(--fg2-theme-fs-body, 12.5px); }
.fgs-input.bad { border-color: var(--fg2-theme-danger, #a94242); }
.asr-tag { margin-left: 4px; font-weight: 600; }
.asr-note { color: var(--fg2-theme-warn, #f2be55) !important; }
.fgs-row-label small.fgs-error { color: var(--fg2-status-danger-fg, #ff8c94); }
</style>
