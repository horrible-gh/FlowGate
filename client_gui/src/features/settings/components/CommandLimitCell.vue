<template>
  <span class="clc" :data-setting="item.key">
    <input
      v-model="text"
      class="fgs-input clc-num"
      :class="{ bad: !!problem }"
      inputmode="decimal"
      autocomplete="off"
      :aria-label="label"
      :aria-invalid="problem ? 'true' : undefined"
      :title="problem || undefined"
      data-testid="limit-input"
      @keydown.enter.prevent="blurTarget"
      @blur="commitText"
    />
    <select
      v-if="units.length > 1"
      :value="unitId"
      class="fgs-input clc-unit"
      :aria-label="label"
      data-testid="limit-unit"
      @change="changeUnit"
    >
      <option v-for="unit in units" :key="unit.id" :value="unit.id">{{ unit.label }}</option>
    </select>
    <span v-else-if="units.length === 1" class="clc-unit-text">{{ units[0].label }}</span>
    <slot />
    <small v-if="problem" class="clc-problem" role="alert" data-testid="setting-problem">{{ problem }}</small>
  </span>
</template>

<script setup lang="ts">
// One number of the Command execution limit table: CPU, RAM or concurrency of a line. Same rules as
// AutoSettingRow -- nothing is saved while typing, the value is committed when the field is left or
// Enter is pressed, a value outside min..max is not committed and the rule is shown under it.
// Choosing another unit only shows the same amount in it (512 MB → 0.5 GB) and saves nothing; the
// limit is saved when the number is committed.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { SettingUnit } from './AutoSettingRow.vue'
import { amountText, parseAmount } from './commandBudget'
import type { RuntimeItem } from '../systemRuntimeApi'

const props = withDefaults(
  defineProps<{
    item: RuntimeItem
    label: string
    units?: SettingUnit[]
    /** A rule the server refused this value for. */
    serverProblem?: string
  }>(),
  { units: () => [], serverProblem: '' },
)

const emit = defineEmits<{ commit: [value: number] }>()
const { t } = useI18n()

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

const factorOf = (id: string) => props.units.find((u) => u.id === id)?.factor ?? 1
const factor = () => factorOf(unitId.value)

function show(value: unknown) {
  const unit = unitFor(Number(value))
  unitId.value = unit?.id ?? ''
  text.value = amountText(Number(value), unit?.factor ?? 1)
  localProblem.value = ''
}

watch(() => props.item.value, show, { immediate: true })

/** The amount the field stands for now: what was typed if it reads as one, else the saved value. */
function currentAmount(): number {
  return parseAmount(text.value, factor()) ?? Number(props.item.value)
}

function changeUnit(event: Event) {
  const amount = currentAmount()
  unitId.value = (event.target as HTMLSelectElement).value
  text.value = amountText(amount, factor())
  localProblem.value = ''
}

function problemOf(): string {
  const value = parseAmount(text.value, factor())
  if (value === null) return t('gui.settings.auto.whole_number')
  const { min, max } = props.item
  if (max !== null && value > max) return t('gui.settings.auto.at_most', { max: Math.floor(max / factor()) })
  if (min !== null && value < min) return t('gui.settings.auto.at_least', { min: Math.ceil(min / factor()) })
  return ''
}

function blurTarget(event: Event) {
  (event.target as HTMLElement).blur()
}

function commitText() {
  // An amount shown as rounded in this unit (500 MB → 0.49 GB) stands for the saved value as it is.
  if (text.value.trim() === amountText(Number(props.item.value), factor())) {
    localProblem.value = ''
    return
  }
  const found = problemOf()
  localProblem.value = found
  if (found) return
  const value = parseAmount(text.value, factor())!
  if (value === props.item.value) return
  emit('commit', value)
}
</script>

<style scoped>
.clc { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.fgs-input.clc-num { width: 64px; text-align: right; padding-left: 8px; padding-right: 8px; }
.fgs-input.clc-unit { width: 64px; padding-left: 6px; padding-right: 6px; }
.clc-unit-text { color: var(--fg2-theme-muted, #94a8c0); font-size: var(--fg2-theme-fs-body, 12.5px); }
.fgs-input.bad { border-color: var(--fg2-theme-danger, #a94242); }
.clc-problem { flex-basis: 100%; font-size: var(--fg2-theme-fs-sub, 11.5px); color: var(--fg2-status-danger-fg, #ff8c94); }
</style>
