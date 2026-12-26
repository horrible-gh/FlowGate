<template>
  <!-- Card follow-up: the ⚙ Conversation tab's [Number][up to ▾ / Off], drawn like ComposerDurationInput. The value is a count,
       or null for Off (the number box is then disabled and shows —). A typed number saves on Enter / blur, Esc puts the
       shown value back; only whole numbers in min~max are kept (pulled to the nearest end). Picking up to from Off
       starts at `fallback`. -->
  <span class="cci" :data-test="dataTest">
    <input
      v-model="text"
      type="text"
      inputmode="numeric"
      autocomplete="off"
      class="cci-num"
      :placeholder="unit === 'none' ? '—' : ''"
      :disabled="disabled || unit === 'none'"
      :aria-label="label"
      :data-test="`${dataTest}-value`"
      @input="onInput"
      @keydown.enter.prevent="commitText"
      @keydown.esc.stop.prevent="revert"
      @blur="commitText"
    />
    <select
      :value="unit"
      class="cci-unit"
      :disabled="disabled"
      :aria-label="label"
      :data-test="`${dataTest}-unit`"
      @change="onUnitChange($event.target as HTMLSelectElement)"
    >
      <option value="times">{{ t('gui.conversation.settings.card_followup_times') }}</option>
      <option value="none">{{ t('gui.conversation.settings.card_followup_none') }}</option>
    </select>
  </span>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

const props = withDefaults(defineProps<{
  /** The count, or null for Off. */
  modelValue: number | null
  min: number
  max: number
  /** The count up to starts at when picked from Off. */
  fallback: number
  disabled?: boolean
  label?: string
  dataTest?: string
}>(), { disabled: false, label: '', dataTest: 'count' })

const emit = defineEmits<{ 'update:modelValue': [count: number | null] }>()

const { t } = useI18n()

const unit = ref<'times' | 'none'>('times')
const text = ref('')

function revert(): void {
  unit.value = props.modelValue == null ? 'none' : 'times'
  text.value = props.modelValue == null ? '' : String(props.modelValue)
}

watch(() => props.modelValue, revert, { immediate: true })

const clamp = (n: number) => Math.min(props.max, Math.max(props.min, n))

function save(count: number | null): void {
  if (count === props.modelValue) {
    revert()
    return
  }
  emit('update:modelValue', count)
}

function onInput(): void {
  const digits = text.value.replace(/\D+/g, '')
  if (digits !== text.value) text.value = digits
}

function commitText(): void {
  if (unit.value === 'none') return
  const s = text.value.trim()
  if (!/^\d+$/.test(s)) {
    revert()
    return
  }
  const count = clamp(Number(s))
  text.value = String(count)
  save(count)
}

function onUnitChange(select: HTMLSelectElement): void {
  if (select.value === 'none') {
    unit.value = 'none'
    text.value = ''
    save(null)
    return
  }
  unit.value = 'times'
  const count = props.modelValue ?? props.fallback
  text.value = String(count)
  save(count)
}
</script>

<style scoped>
.cci {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 4px;
  min-width: 0;
}

.cci-num,
.cci-unit {
  height: var(--csx-control-height, 26px);
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  border: 1px solid var(--fg2-field-line, var(--fg2-line-strong));
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-field, var(--fg2-bg));
  color: var(--fg2-text);
  font: inherit;
  padding: 0 5px;
}

.cci-num:disabled,
.cci-unit:disabled {
  cursor: not-allowed;
  opacity: var(--fg2-control-disabled-opacity);
}

.cci-num:focus-visible,
.cci-unit:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}
</style>
