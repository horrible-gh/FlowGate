<template>
  <div ref="root" class="ui-combobox">
    <input
      :id="id"
      class="ui-combobox-input"
      :class="{ 'is-invalid': invalid }"
      type="text"
      role="combobox"
      autocomplete="off"
      aria-autocomplete="list"
      :aria-expanded="listOpen"
      :aria-controls="listOpen ? listId : undefined"
      :aria-activedescendant="activeId"
      :value="modelValue"
      :maxlength="maxlength"
      :placeholder="placeholder"
      :disabled="disabled"
      :aria-invalid="invalid || undefined"
      @focus="show"
      @click="show"
      @input="onInput"
      @keydown="onKeydown"
      @blur="hide"
    />
    <ul v-if="listOpen" :id="listId" class="ui-combobox-list" role="listbox">
      <li
        v-for="(opt, i) in shown"
        :id="`${listId}-${i}`"
        :key="opt.value"
        class="ui-combobox-option"
        :class="{ active: i === active }"
        role="option"
        :aria-selected="opt.value === modelValue"
        @mousedown.prevent="pick(opt.value)"
        @mousemove="active = i"
      >{{ opt.label }}</li>
    </ul>
  </div>
</template>

<script lang="ts">
// Module scope, so every instance gets its own list id.
let comboboxSeq = 0
</script>

<script setup lang="ts">
// Domain-free combobox: opening shows the whole list, typing filters it, and a value that is
// not in the list can still be typed. The list is a suggestion, never an allowlist.
import { computed, ref } from 'vue'

export interface ComboboxOption {
  value: string
  label: string
}

const props = withDefaults(
  defineProps<{
    modelValue?: string
    options: ComboboxOption[]
    id?: string
    placeholder?: string
    maxlength?: number | string
    disabled?: boolean
    invalid?: boolean
  }>(),
  { modelValue: '', disabled: false, invalid: false },
)

const emit = defineEmits<{ 'update:modelValue': [value: string] }>()

const listId = `ui-combobox-list-${++comboboxSeq}`
const open = ref(false)
const typed = ref(false)
const active = ref(-1)

const shown = computed(() => {
  const query = props.modelValue.trim().toLowerCase()
  if (!typed.value || !query) return props.options
  return props.options.filter((opt) => opt.value.toLowerCase().includes(query) || opt.label.toLowerCase().includes(query))
})

// The popup exists only while it has something to show; the ARIA state follows that.
const listOpen = computed(() => open.value && shown.value.length > 0)

const activeId = computed(() => (listOpen.value && active.value >= 0 && active.value < shown.value.length
  ? `${listId}-${active.value}`
  : undefined))

function show() {
  if (props.disabled) return
  open.value = true
  typed.value = false
  active.value = -1
}

function hide() {
  open.value = false
}

function onInput(event: Event) {
  open.value = true
  typed.value = true
  active.value = -1
  emit('update:modelValue', (event.target as HTMLInputElement).value)
}

function pick(value: string) {
  emit('update:modelValue', value)
  open.value = false
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    if (!open.value) { show(); return }
    const last = shown.value.length - 1
    if (last < 0) return
    const step = event.key === 'ArrowDown' ? 1 : -1
    active.value = active.value < 0 ? (step > 0 ? 0 : last) : (active.value + step + last + 1) % (last + 1)
  } else if (event.key === 'Enter' && open.value && active.value >= 0 && shown.value[active.value]) {
    event.preventDefault()
    pick(shown.value[active.value].value)
  } else if (event.key === 'Escape' && open.value) {
    event.stopPropagation()
    open.value = false
  }
}
</script>

<style scoped>
.ui-combobox {
  position: relative;
  width: 100%;
  min-width: 0;
}

.ui-combobox-input {
  height: var(--fg2-control-h-md);
  width: 100%;
  min-width: 0;
  padding: 0 var(--fg2-control-pad-x);
  border: 1px solid var(--fg2-field-line, var(--fg2-line-strong));
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-field, var(--fg2-control-surface));
  color: var(--fg2-text);
  font-size: var(--fg2-control-font-size);
}

.ui-combobox-input:disabled {
  color: var(--fg2-muted);
  cursor: not-allowed;
  opacity: var(--fg2-control-disabled-opacity);
}

.ui-combobox-input:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

.ui-combobox-input.is-invalid {
  border-color: var(--fg2-control-invalid-border);
}

.ui-combobox-list {
  position: absolute;
  z-index: 20;
  top: calc(100% + 2px);
  left: 0;
  right: 0;
  max-height: 220px;
  margin: 0;
  padding: 2px 0;
  overflow-y: auto;
  list-style: none;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-theme-panel, #0d1a28);
}

.ui-combobox-option {
  padding: 6px var(--fg2-control-pad-x);
  color: var(--fg2-text);
  font-size: var(--fg2-control-font-size);
  cursor: pointer;
}

.ui-combobox-option.active {
  background: var(--fg2-selected, rgba(147, 167, 189, 0.2));
}
</style>

<style>
/* Phones and tablets — 16px text (iOS zooms into smaller fields) and a 44px field. */
html[data-device]:not([data-device='desktop']) .ui-combobox-input {
  min-height: 44px;
  font-size: 16px;
}
</style>
