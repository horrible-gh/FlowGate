<template>
  <div class="membed" :class="`is-${kind}`" :data-test="`mobile-more-${kind}`">
    <MeAccountSettingsView v-if="kind === 'account'" embedded />
    <MeSecuritySettingsView v-else-if="kind === 'security'" embedded />
    <SystemAgentSettingsView v-else-if="kind === 'agents'" personal embedded />
    <AiProvidersPanel v-else-if="kind === 'ai'" mine-only basic-only />
    <MeThemePanel v-else-if="kind === 'theme'" />
    <QuestionPolicyPanel v-else />
  </div>
</template>

<script setup lang="ts">
// More › a settings screen: the Designer windows' own content (the theme, my account, security, agents, my AI, the question
// policy) without the window around it. Loaded only when its row is opened, so the Designer's settings code stays out of
// the first phone screen. My AI is the list with only the default pick and the on / off switch.
import { defineAsyncComponent } from 'vue'
import '@/features/settings/settings.css'

export type MoreEmbedKind = 'theme' | 'account' | 'security' | 'agents' | 'ai' | 'policy'

defineProps<{ kind: MoreEmbedKind }>()

const MeThemePanel = defineAsyncComponent(() => import('@/features/settings/components/MeThemePanel.vue'))
const MeAccountSettingsView = defineAsyncComponent(() => import('@/features/settings/views/MeAccountSettingsView.vue'))
const MeSecuritySettingsView = defineAsyncComponent(() => import('@/features/settings/views/MeSecuritySettingsView.vue'))
const SystemAgentSettingsView = defineAsyncComponent(() => import('@/features/settings/views/SystemAgentSettingsView.vue'))
const AiProvidersPanel = defineAsyncComponent(() => import('@/features/ai/providers/AiProvidersPanel.vue'))
const QuestionPolicyPanel = defineAsyncComponent(() => import('@/features/ai/policy/QuestionPolicyPanel.vue'))
</script>

<style scoped>
.membed {
  height: 100%;
  min-height: 0;
  overflow: auto;
  padding: 12px;
  box-sizing: border-box;
  color: var(--fg2-text);
  font-size: var(--fg2-fs-body);
}

/* The screen title already names the page, so the page heading is left out; the panel is not a card on a phone. */
.membed :deep(.fgs-phead) {
  display: none;
}

.membed :deep(.fgs-panel) {
  margin: 0;
  border: 0;
  border-radius: 0;
  background: none;
  box-shadow: none;
}

.membed :deep(.fgs-panel-body) {
  padding: 0;
  overflow-x: auto;
}

.membed :deep(.fgs-sec) {
  margin-bottom: 14px;
}

.membed :deep(.fgs-sec-head) {
  margin-bottom: 8px;
}

/* Touch: 44px fields with 16px text (no iOS zoom). 36px buttons with 44px ::after areas, content-high rows. */
.membed :deep(select),
.membed :deep(input:not([type='checkbox']):not([type='radio'])),
.membed :deep(textarea) {
  min-height: 44px;
  font-size: 16px;
}

.membed :deep(.fgs-row) {
  min-height: 36px;
}

.membed :deep(button:not(.radio):not(.grip)) {
  position: relative;
  min-width: 36px;
  min-height: 36px;
}

.membed :deep(button:not(.radio):not(.grip)::after) {
  content: '';
  position: absolute;
  /* centred, at least 44×44 whatever the button's border */
  top: 50%;
  left: 50%;
  width: max(100%, 44px);
  height: max(100%, 44px);
  transform: translate(-50%, -50%);
}

.membed.is-agents :deep(.agent-page-head) {
  justify-content: flex-end;
  margin-bottom: 10px;
}

.membed.is-agents :deep(.agent-page-head h2) {
  display: none;
}

.membed.is-agents :deep(.agent-row) {
  padding: 10px 12px;
  gap: 12px;
}

.membed.is-ai {
  padding: 0;
}

.membed.is-ai :deep(.ai-providers-panel) {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: 12px;
  box-sizing: border-box;
}

.membed.is-ai :deep(.ai-providers-panel .page-title) {
  display: none;
}

.membed.is-ai :deep(.ai-providers-panel .detail-panel) {
  flex: 1 1 auto;
  min-height: 0;
  margin-bottom: 0;
}

.membed.is-ai :deep(.ai-providers-panel .provider-cards) {
  flex: 1;
  min-height: 0;
  overflow: auto;
}

.membed.is-ai :deep(.ai-providers-panel .detail-toolbar) {
  height: auto;
  min-height: 52px;
  padding: 8px 12px;
  flex-wrap: wrap;
  gap: 8px 12px;
}

.membed.is-ai :deep(.ai-providers-panel .detail-search) {
  min-width: 120px;
  flex: 1 1 120px;
}

/* The provider cards keep fixed dark colours in aiCards.css (the Designer's dark panel). On the phone they take the theme
   tokens instead, so the card face, the name and the small texts follow the current theme. The Designer's own list is unchanged. */
.membed.is-ai :deep(.ai-providers-panel .page-sub),
.membed.is-ai :deep(.ai-providers-panel .name-box b) {
  color: var(--fg2-text);
}

.membed.is-ai :deep(.ai-providers-panel .detail-panel) {
  background: var(--fg2-panel);
}

.membed.is-ai :deep(.ai-providers-panel .provider-card),
.membed.is-ai :deep(.ai-providers-panel .detail-search) {
  background: var(--fg2-control-surface-flat);
}

.membed.is-ai :deep(.ai-providers-panel .detail-search) {
  color: var(--fg2-muted);
}

.membed.is-ai :deep(.ai-providers-panel .detail-search input) {
  color: var(--fg2-text);
}

.membed.is-ai :deep(.ai-providers-panel .rank),
.membed.is-ai :deep(.ai-providers-panel .grip) {
  color: var(--fg2-muted-2);
}

.membed.is-ai :deep(.ai-providers-panel .badge),
.membed.is-ai :deep(.ai-providers-panel .role) {
  background: var(--fg2-control-surface-flat);
  border-color: var(--fg2-line-strong);
  color: var(--fg2-control-fg);
}

.membed.is-ai :deep(.ai-providers-panel .role.cyan) {
  background: var(--fg2-status-success-bg);
  border-color: var(--fg2-status-success-border);
  color: var(--fg2-status-success-fg);
}

.membed.is-ai :deep(.ai-providers-panel .role.indigo) {
  background: var(--fg2-status-info-bg);
  border-color: var(--fg2-status-info-border);
  color: var(--fg2-status-info-fg);
}

.membed.is-ai :deep(.ai-providers-panel .role.purple) {
  background: var(--fg2-status-warning-bg);
  border-color: var(--fg2-status-warning-border);
  color: var(--fg2-status-warning-fg);
}

.membed.is-ai :deep(.ai-providers-panel .status-chip) {
  color: var(--fg2-status-success-fg);
}

.membed.is-ai :deep(.ai-providers-panel .status-chip.off) {
  color: var(--fg2-muted);
}

.membed.is-ai :deep(.ai-providers-panel .radio) {
  border-color: var(--fg2-line-strong);
}

.membed.is-ai :deep(.ai-providers-panel .radio.on) {
  border-color: var(--fg2-blue);
}

.membed.is-ai :deep(.ai-providers-panel .radio.on::after) {
  background: var(--fg2-blue);
}

/* Following the system default: shown, but dimmer than my own pick (as in the Designer). */
.membed.is-ai :deep(.ai-providers-panel .radio.on.follow) {
  opacity: 0.6;
}

.membed.is-policy {
  padding: 0;
}

.membed.is-policy :deep(.question-policy) {
  display: flex;
  flex-direction: column;
  height: 100%;
  max-width: none;
  padding: 12px;
  box-sizing: border-box;
}

.membed.is-policy :deep(textarea#question-policy-body) {
  flex: 1 1 auto;
  min-height: 160px;
  margin: 10px 0;
  resize: none;
}

.membed.is-policy :deep(.question-policy > header),
.membed.is-policy :deep(.question-policy > footer) {
  flex: none;
  flex-wrap: wrap;
}

.membed.is-policy :deep(.question-policy > p[role='alert']) {
  flex: none;
  margin: 8px 0 0;
}
</style>
