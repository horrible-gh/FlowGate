<template>
  <!-- The base-branch list of the Group windows: its own listbox, so a branch can carry its badge. The list opens in
       the page flow (it pushes what is below), so a narrow or short window scrolls instead of cutting it off. -->
  <div class="branch-select">
    <button :id="id" ref="trigger" type="button" class="branch-select-trigger" role="combobox" aria-haspopup="listbox"
      :aria-expanded="open ? 'true' : 'false'" :aria-controls="listId"
      :aria-activedescendant="open && activeIndex >= 0 ? `${id}-opt-${activeIndex}` : undefined"
      :value="modelValue ?? ''" :disabled="disabled" :data-test="dataTest"
      @click="toggle" @keydown="onKeydown" @blur="close">
      <svg class="branch-select-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true">
        <circle cx="5.5" cy="4.5" r="2" stroke="currentColor" stroke-width="1.5" />
        <circle cx="5.5" cy="15.5" r="2" stroke="currentColor" stroke-width="1.5" />
        <circle cx="15" cy="8" r="2" stroke="currentColor" stroke-width="1.5" />
        <path d="M5.5 6.5v7M13 8h-3.2C7.5 8 5.5 10 5.5 12.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
      </svg>
      <span class="branch-select-text" :class="{ 'is-dim': !modelValue }" :title="selected?.label">{{ selected?.label ?? placeholder ?? '' }}</span>
      <svg class="branch-select-chevron" viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <path d="m4 6 4 4 4-4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
      </svg>
    </button>
    <ul v-if="open" :id="listId" class="branch-select-list" role="listbox" :aria-label="label" :data-test="`${dataTest}-list`"
      @mousedown.prevent>
      <li v-for="(option, index) in options" :id="`${id}-opt-${index}`" :key="option.value" role="option"
        class="branch-select-option" :class="{ 'is-selected': option.value === modelValue, 'is-active': index === activeIndex }"
        :aria-selected="option.value === modelValue ? 'true' : 'false'" :data-value="option.value" :data-test="`${dataTest}-option`"
        @click="pick(option.value)" @mousemove="activeIndex = index">
        <span class="branch-select-name">{{ option.label }}</span>
        <span v-if="option.tag" class="branch-select-tag">{{ option.tag }}</span>
      </li>
    </ul>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'

export interface BranchSelectOption {
  /** The branch name; '' = 「지정 안 함」. */
  readonly value: string
  readonly label: string
  readonly tag?: string
}

const props = defineProps<{
  id: string
  /** null = nothing chosen yet (the placeholder shows). */
  modelValue: string | null
  options: readonly BranchSelectOption[]
  label: string
  dataTest: string
  placeholder?: string
  disabled?: boolean
}>()
const emit = defineEmits<{ 'update:modelValue': [value: string] }>()

const trigger = ref<HTMLButtonElement | null>(null)
const open = ref(false)
const activeIndex = ref(-1)
const listId = computed(() => `${props.id}-list`)
const selected = computed(() => props.options.find((option) => option.value === props.modelValue) ?? null)

function show() {
  if (props.disabled || !props.options.length) return
  open.value = true
  activeIndex.value = Math.max(0, props.options.findIndex((option) => option.value === props.modelValue))
}
function close() {
  open.value = false
  activeIndex.value = -1
}
function toggle() {
  if (open.value) close()
  else show()
}
function pick(value: string) {
  emit('update:modelValue', value)
  close()
  trigger.value?.focus()
}
function onKeydown(event: KeyboardEvent) {
  if (!open.value) {
    if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(event.key)) {
      event.preventDefault()
      show()
    }
    return
  }
  const last = props.options.length - 1
  if (event.key === 'ArrowDown') activeIndex.value = Math.min(last, activeIndex.value + 1)
  else if (event.key === 'ArrowUp') activeIndex.value = Math.max(0, activeIndex.value - 1)
  else if (event.key === 'Home') activeIndex.value = 0
  else if (event.key === 'End') activeIndex.value = last
  else if (event.key === 'Enter' || event.key === ' ') {
    const option = props.options[activeIndex.value]
    if (option) pick(option.value)
  } else if (event.key === 'Escape') {
    // Close only the list; the dialog's own Escape must not fire on the same press.
    event.stopPropagation()
    close()
  } else {
    if (event.key === 'Tab') close()
    return
  }
  event.preventDefault()
}
watch(() => props.disabled, (off) => { if (off) close() })
</script>

<style scoped>
.branch-select { min-width: 0; }
.branch-select-trigger {
  display: flex;
  align-items: center;
  gap: 9px;
  width: 100%;
  min-width: 0;
  height: var(--fg2-control-h-md);
  box-sizing: border-box;
  padding: 0 var(--fg2-control-pad-x);
  border: 1px solid var(--fg2-field-line, var(--fg2-line-strong));
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-field, var(--fg2-control-surface));
  color: var(--fg2-text);
  font-family: inherit;
  font-size: var(--fg2-control-font-size);
  text-align: left;
  cursor: pointer;
}
.branch-select-trigger:disabled { cursor: default; opacity: var(--fg2-control-disabled-opacity); }
.branch-select-trigger:focus-visible { outline: 2px solid var(--fg2-focus); outline-offset: 1px; }
.branch-select-icon, .branch-select-chevron { flex: none; color: var(--fg2-muted); }
.branch-select-icon { width: 15px; height: 15px; }
.branch-select-chevron { width: 14px; height: 14px; }
.branch-select-text { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.branch-select-text.is-dim { color: var(--fg2-muted); }
.branch-select-list {
  max-height: 200px;
  margin: 4px 0 0;
  padding: 0;
  overflow-y: auto;
  list-style: none;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-panel);
  font-size: var(--fg2-control-font-size);
}
.branch-select-option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 13px;
  color: var(--fg2-text);
  cursor: pointer;
}
.branch-select-option.is-active { background: var(--fg2-hover, #1a3048); }
.branch-select-option.is-selected { background: var(--fg2-selected, #1d3a5c); }
.branch-select-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.branch-select-tag {
  flex: none;
  padding: 2px 6px;
  border: 1px solid var(--fg2-theme-info-line, #2f5f8c);
  border-radius: var(--fg2-theme-r, 5px);
  background: var(--fg2-theme-info-bg, #16324d);
  color: var(--fg2-theme-text, #9fd0ff);
  font-size: var(--fg2-theme-fs-xs, 10.5px);
  line-height: 14px;
}
/* Phones and tablets — as the other fields: 16px text and a 44px field. */
:global(html[data-device]:not([data-device='desktop']) .branch-select-trigger) {
  min-height: 44px;
  font-size: 16px;
}
</style>
