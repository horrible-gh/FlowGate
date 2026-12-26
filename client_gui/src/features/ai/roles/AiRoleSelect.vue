<template>
  <span class="ai-role-select">
    <span ref="field" class="ai-role-field" :class="{ 'has-owner': foreign }">
      <Select class="ai-base-select" :model-value="selected" :options="options" :placeholder="t('gui.aiRoles.unset')" :disabled="disabled" :aria-label="label" @update:model-value="choose" />
      <!-- another user's personal AI the card holds — its name and the owner chip drawn inside the select box,
           the chip right after the name (the name is cut with … first; the chip always shows whole). The select box keeps
           the row's width and its ▼; a press anywhere but the chip opens the list as before. -->
      <span v-if="foreign" class="ai-role-value" data-test="ai-role-value">
        <span class="ai-role-value-name">{{ foreignName }}</span>
        <span ref="chip" class="ai-role-owner" role="note" tabindex="0" :aria-label="ownerHint" :aria-describedby="tipOpen ? tipId : undefined"
          data-test="ai-role-owner" @mouseenter="tipOpen = true" @mouseleave="tipOpen = false" @focus="tipOpen = true" @blur="tipOpen = false">👤 {{ t('gui.aiRoles.owner_chip', { owner: ownerName }) }}</span>
      </span>
    </span>
    <span v-if="unavailable && !plain" role="img" :aria-label="t('gui.inspector.settings.option.missing', { name: displayName || providerId })" :title="cause || state || ''">⚠</span>
    <!-- the chip's bubble under the select box, its arrow at the chip — line 1 🔒 + the owner in bold + where it
         runs, line 2 in grey who may change it. Never a title tooltip. -->
    <FloatingTip v-if="foreign" :id="tipId" :open="tipOpen" :anchor="chip" :below="field" data-test="ai-role-owner-tip">
      <span class="ai-role-tip-line">🔒 {{ ownerWhere[0] }}<strong>{{ ownerName }}</strong>{{ ownerWhere[1] }}</span>
      <span class="ai-role-tip-line ai-role-tip-rule">{{ t('gui.aiRoles.owner_tip_rule') }}</span>
    </FloatingTip>
  </span>
</template>
<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import FloatingTip from '@/components/ui/FloatingTip.vue'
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
// another user's personal AI (named by the server with its owner) is no missing AI — it runs on its owner's Agent.
const foreign = computed(() => providerId.value !== null && !offered.value && !!props.ownerName)
const foreignName = computed(() => props.displayName || providerId.value || '')
const ownerHint = computed(() => (props.ownerName ? t('gui.aiRoles.owner_hint', { owner: props.ownerName }) : ''))
// the bubble's first line around the owner's name (drawn bold between the two parts)
const OWNER_MARK = '\u0000'
const ownerWhere = computed(() => {
  const [before, after = ''] = t('gui.aiRoles.owner_tip_where', { owner: OWNER_MARK }).split(OWNER_MARK)
  return [before, after] as const
})
const unavailable = computed(() => props.state === 'assigned_unavailable' || (providerId.value !== null && !offered.value && !foreign.value))
const options = computed(() => {
  const out = [{ value: 'not_used', label: t('gui.aiRoles.not_used') }, ...props.providers.map(item => ({ value: `assigned:${item.id}`, label: item.name }))]
  if (providerId.value && !offered.value) {
    const name = props.displayName || providerId.value
    out.push({ value: `assigned:${providerId.value}`, label: foreign.value ? name : t('gui.inspector.settings.option.missing', { name }) })
  }
  return out
})
const field = ref<HTMLElement | null>(null)
const chip = ref<HTMLElement | null>(null)
const tipOpen = ref(false)
const tipId = `ai-role-owner-tip-${Math.random().toString(36).slice(2, 10)}`
function choose(value: string) {
  if (props.disabled || !value) return
  emit('update:modelValue', value === 'not_used' ? { kind: 'not_used' } : { kind: 'assigned', providerId: value.slice('assigned:'.length) })
}
</script>
<style scoped>
.ai-role-select { display: flex; align-items: center; gap: 6px; min-width: 0; width: 100%; }
.ai-role-field { position: relative; display: flex; flex: 1; min-width: 0; }
.ai-role-field > select { flex: 1; }
/* the select's own text gives way to the drawn name + chip; its open list keeps its colours */
.ai-role-field.has-owner > select { color: transparent; }
.ai-role-value { position: absolute; inset: 0 34px 0 var(--fg2-control-pad-x, 10px); display: flex; align-items: center; gap: 6px; min-width: 0;
  color: var(--fg2-text); font-size: var(--fg2-control-font-size); pointer-events: none; }
.ai-role-value-name { flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ai-role-owner { display: inline-flex; flex: none; align-items: center; gap: 4px; padding: 0 8px; border: 1px solid var(--fg2-theme-line-strong, #3b5a92); border-radius: 999px;
  background: var(--fg2-btn, #1e2f52); color: var(--fg2-theme-text-2, #b9d2fb); font-size: 11px; line-height: 18px; white-space: nowrap; cursor: help; pointer-events: auto; }
.ai-role-owner:focus-visible { outline: 2px solid var(--fg2-focus); outline-offset: 1px; }
.ai-role-tip-line { display: block; }
.ai-role-tip-rule { color: var(--fg2-muted, #8ea0bd); }
</style>
