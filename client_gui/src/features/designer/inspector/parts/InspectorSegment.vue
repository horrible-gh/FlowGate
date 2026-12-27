<template>
  <!-- the v7 segmented choice (insp-v4 `.seg`): two or three exclusive
       options side by side (Use / Skip · Follow execution method / Human confirmation required · Off / Turn on · Until completion /
       After checking plan). A radio group: one option is on; `disabled` keeps the look and refuses changes.
       `loading` names the option whose request is in flight: it shows a spinner in place of its label (the option keeps
       its width, so nothing beside or under it moves) and is marked busy. `again` names an option that can be pressed
       although it is on. -->
  <span class="inspector-segment" :class="`inspector-segment--${size}`" role="radiogroup" :aria-label="ariaLabel" data-test="inspector-segment">
    <button
      v-for="option in options"
      :key="option.value"
      type="button"
      role="radio"
      class="inspector-segment-option"
      :class="{ 'is-on': option.value === modelValue, 'is-loading': option.value === loading }"
      :aria-checked="option.value === modelValue"
      :aria-busy="option.value === loading || undefined"
      :disabled="disabled || option.disabled || loading !== null"
      :title="option.title ?? undefined"
      data-test="inspector-segment-option"
      :data-value="option.value"
      @click="pick(option.value)"
    ><span v-if="option.value === loading" class="inspector-segment-spinner" aria-hidden="true" data-test="inspector-segment-spinner" /><span class="inspector-segment-label">{{ option.label }}</span></button>
  </span>
</template>

<script setup lang="ts">
export interface InspectorSegmentOption {
  readonly value: string
  readonly label: string
  readonly disabled?: boolean
  readonly title?: string | null
}

const props = withDefaults(
  defineProps<{
    options: readonly InspectorSegmentOption[]
    modelValue: string | null
    disabled?: boolean
    size?: 'sm' | 'md'
    ariaLabel?: string
    /** The value of the option whose request is in flight (a spinner on it), or null. */
    loading?: string | null
    /** The value of the option that is picked again when it is pressed while it is on, or null. */
    again?: string | null
  }>(),
  { disabled: false, size: 'sm', ariaLabel: undefined, loading: null, again: null },
)

const emit = defineEmits<{ 'update:modelValue': [value: string] }>()

function pick(value: string) {
  if (props.disabled || props.loading !== null || (value === props.modelValue && value !== props.again)) return
  emit('update:modelValue', value)
}
</script>

<style scoped>
.inspector-segment {
  display: inline-flex;
  flex: 0 0 auto;
  overflow: hidden;
  border: 1px solid var(--fg2-field-line, #2d4d6d);
  border-radius: var(--fg2-theme-r, 7px);
  background: var(--fg2-btn, #0b1b2d);
}

.inspector-segment-option {
  position: relative;
  height: 28px;
  padding: 0 11px;
  border: 0;
  background: transparent;
  color: var(--fg2-theme-muted, #9fb5ca);
  font-size: 12px;
  cursor: pointer;
}

.inspector-segment--md .inspector-segment-option {
  height: 30px;
  padding: 0 14px;
}

.inspector-segment-option + .inspector-segment-option {
  border-left: 1px solid var(--fg2-theme-line, #2d4d6d);
}

.inspector-segment-option.is-on {
  background: var(--fg2-selected, #12355c);
  color: var(--fg2-theme-text, #d8ecff);
}

.inspector-segment-option:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

/* The option in flight: its label keeps the width (hidden, not removed), the spinner sits over it, and it is not dimmed. */
.inspector-segment-option.is-loading:disabled {
  cursor: progress;
  opacity: 1;
}

.inspector-segment-option.is-loading .inspector-segment-label {
  visibility: hidden;
}

.inspector-segment-spinner {
  position: absolute;
  top: 50%;
  left: 50%;
  width: 12px;
  height: 12px;
  margin: -6px 0 0 -6px;
  box-sizing: border-box;
  border: 2px solid rgba(255, 255, 255, 0.35);
  border-top-color: currentColor;
  border-radius: 50%;
  animation: inspector-segment-spin 0.7s linear infinite;
}

@keyframes inspector-segment-spin {
  to {
    transform: rotate(360deg);
  }
}

.inspector-segment-option:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}
</style>
