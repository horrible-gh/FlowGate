<template>
  <!-- one field's own save state beside its control - "saving" while its value is queued / on its way,
       "saved" only after the server's answer carried the requested value, and a retry for a refused one (the refusal itself
       is the failure icon). Text and button only; nothing here locks another control. -->
  <span v-if="state === 'saving' || state === 'saved'" class="inspector-field-state" :data-field-state="state" :data-mark-field="field" role="status">{{ state === 'saving' ? saving : saved }}</span>
  <button v-else-if="state === 'failed'" type="button" class="inspector-field-retry" data-test="check-settings-retry" :data-mark-field="field" :disabled="disabled" @click="emit('retry')">{{ retry }}</button>
</template>

<script setup lang="ts">
import type { FieldSaveState } from './checkSettingsModel'

defineProps<{
  field: string
  state?: FieldSaveState
  saving: string
  saved: string
  retry: string
  disabled?: boolean
}>()
const emit = defineEmits<{ (e: 'retry'): void }>()
</script>

<style scoped>
.inspector-field-state { flex: none; color: var(--fg2-theme-muted, #94a8bd); font-size: var(--fg2-theme-fs-sub, 11.5px); white-space: nowrap; }
.inspector-field-state[data-field-state='saved'] { color: var(--fg2-theme-ok, #6fcf97); }
.inspector-field-retry { flex: none; padding: 0 6px; height: 20px; border: 1px solid var(--fg2-theme-line-strong, rgba(116, 157, 192, 0.35)); border-radius: var(--fg2-theme-r, 4px); background: transparent; color: var(--fg2-theme-text-2, #a9c2db); font-size: var(--fg2-theme-fs-sub, 11.5px); cursor: pointer; }
.inspector-field-retry:disabled { opacity: .5; cursor: default; }
.inspector-field-retry:focus-visible { outline: 2px solid var(--fg2-accent, #7cb7ff); outline-offset: 2px; }
</style>
