<template>
  <span class="ai-role-select">
    <Select class="ai-base-select" :model-value="selected" :options="options" :placeholder="t('gui.aiRoles.unset')" :disabled="disabled" :aria-label="label" @update:model-value="choose" />
    <!-- F138 TC7: another user's personal AI the card holds — a badge naming its owner; its hover tells where it runs and who may set it back. -->
    <span v-if="foreign" class="ai-role-owner" role="note" tabindex="0" :aria-label="ownerHint" :title="ownerHint" data-test="ai-role-owner">👤 {{ t('gui.aiRoles.owner_chip', { owner: ownerName }) }}</span>
    <span v-if="unavailable && !plain" role="img" :aria-label="t('gui.inspector.settings.option.missing', { name: displayName || providerId })" :title="cause || state || ''">⚠</span>
  </span>
</template>
<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import Select from '@/components/ui/Select.vue'
import '../aiBaseSelect.css'
import { installAiRoleMessages } from './messages'
import type { AiRoleValue, AiRoleOption } from './types'
const props = defineProps<{ modelValue: AiRoleValue | null; providers: readonly AiRoleOption[]; label: string; displayName?: string | null; state?: string; cause?: string | null; disabled?: boolean; plain?: boolean; ownerName?: string | null }>()
// `plain` (the Inspector AI tab) draws the select only — no ⚠ beside an unavailable AI.
const emit = defineEmits<{ 'update:modelValue': [value: AiRoleValue] }>()
const composer = useI18n({ useScope: 'global' }); installAiRoleMessages(composer)
const { t } = composer
// UI tokens are never sent to the API and cannot collide with an AI identifier.
const providerId = computed(() => props.modelValue?.kind === 'assigned' ? props.modelValue.providerId : null)
const selected = computed(() => props.modelValue?.kind === 'not_used' ? 'not_used' : providerId.value === null ? '' : `assigned:${providerId.value}`)
const offered = computed(() => providerId.value !== null && props.providers.some(item => item.id === providerId.value))
// F138 TC7: another user's personal AI (named by the server with its owner) is no missing AI — it runs on its owner's Agent.
const foreign = computed(() => providerId.value !== null && !offered.value && !!props.ownerName)
const ownerHint = computed(() => (props.ownerName ? t('gui.aiRoles.owner_hint', { owner: props.ownerName }) : ''))
const unavailable = computed(() => props.state === 'assigned_unavailable' || (providerId.value !== null && !offered.value && !foreign.value))
const options = computed(() => {
  const out = [{ value: 'not_used', label: t('gui.aiRoles.not_used') }, ...props.providers.map(item => ({ value: `assigned:${item.id}`, label: item.name }))]
  if (providerId.value && !offered.value) {
    const name = props.displayName || providerId.value
    out.push({ value: `assigned:${providerId.value}`, label: foreign.value ? name : t('gui.inspector.settings.option.missing', { name }) })
  }
  return out
})
function choose(value: string) {
  if (props.disabled || !value) return
  emit('update:modelValue', value === 'not_used' ? { kind: 'not_used' } : { kind: 'assigned', providerId: value.slice('assigned:'.length) })
}
</script>
<style scoped>
.ai-role-select { display: flex; align-items: center; gap: 6px; min-width: 0; width: 100%; }
.ai-role-select > select { flex: 1; }
.ai-role-owner { display: inline-flex; flex: none; align-items: center; gap: 4px; padding: 0 9px; border: 1px solid #3b5a92; border-radius: 999px;
  background: #1e2f52; color: #b9d2fb; font-size: 11px; line-height: 18px; white-space: nowrap; cursor: help; }
</style>
