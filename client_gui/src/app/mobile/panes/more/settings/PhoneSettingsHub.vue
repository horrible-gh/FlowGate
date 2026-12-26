<template>
  <div class="phub" data-test="phone-settings-hub">
    <Alert v-if="notice" tone="warning" dismissible :dismiss-label="t('gui.settings.notice_close')" data-testid="settings-access-notice" @dismiss="clearNotice">
      {{ notice === 'no_permission' ? t('gui.settings.access_denied_permission') : t('gui.settings.access_denied') }}
    </Alert>

    <section v-if="showAttention" class="phub-sec" data-testid="hub-attention">
      <h2>{{ t('gui.settings.hub.attention') }}<small v-if="attention.length">{{ t('gui.settings.hub.attention_count', { n: attention.length }) }}</small></h2>
      <ErrorState v-if="attentionError" compact :title="t('gui.settings.hub.attention_failed')" :message="attentionError" data-testid="hub-attention-error">
        <template #action><Button variant="secondary" @click="loadAttention">{{ t('gui.common.retry') }}</Button></template>
      </ErrorState>
      <LoadingState v-else-if="!agentList" inline size="sm" :label="t('gui.common.loading')" />
      <p v-else-if="!attention.length" class="phub-none" data-testid="hub-attention-empty">{{ t('gui.settings.hub.attention_empty') }}</p>
      <button v-for="item in attention" v-else :key="item.key" type="button" class="phub-row" :data-attention="item.id" @click="openAgent(item.id)">
        <span class="phub-mark" :class="`is-${item.tone}`"><SettingsIcon :name="item.icon" size="sm" /></span>
        <span class="phub-text"><b>{{ item.title }}</b><small>{{ item.sub }}</small></span>
        <SettingsIcon name="chev" size="sm" />
      </button>
    </section>

    <section v-if="cards.length" class="phub-sec">
      <h2>{{ t('gui.settings.hub.section') }}</h2>
      <div class="phub-grid">
        <button v-for="card in cards" :key="card.key" type="button" class="phub-card" :data-scope-card="card.key" @click="openScope(card.key)">
          <SettingsIcon :name="card.icon" size="lg" />
          <b>{{ card.title }}</b>
          <small>{{ namesOf(card) }}</small>
        </button>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
// The phone's first settings screen: the Agents that need a look and the scopes, from the data of the PC overview
// (features/settings/components/useSettingsHub.ts). A scope opens the list of its screens.
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import Alert from '@/components/ui/Alert.vue'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import SettingsIcon from '@/features/settings/SettingsIcon.vue'
import { useSettingsHub, type ScopeCard } from '@/features/settings/components/useSettingsHub'
import type { SettingsScopeKey } from '@/features/settings/settingsMenu'
import { phoneScopePath } from './phoneSettingsRouter'

const { t } = useI18n()
const router = useRouter()
const { notice, clearNotice, showAttention, agentList, attentionError, loadAttention, attention, openAgent, cards } = useSettingsHub()

/** The names of the scope's screens; My settings also has the two that are windows on the PC. */
function namesOf(card: ScopeCard): string {
  const own = card.key === 'me' ? [t('gui.taskbar.group_cards'), t('gui.settings.preferences.title')] : []
  return [...card.tags, ...own].join(' · ')
}

function openScope(scope: SettingsScopeKey): void {
  void router.push(scope === 'project' ? '/settings/project' : phoneScopePath(scope))
}
</script>

<style scoped>
.phub {
  height: 100%;
  box-sizing: border-box;
  overflow: auto;
  display: grid;
  align-content: start;
  grid-template-columns: minmax(0, 1fr);
  gap: 18px;
  padding: 12px;
  color: var(--fg2-text);
  font-size: var(--fg2-fs-body);
}

.phub-sec {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 8px;
}

.phub-sec h2 {
  margin: 0;
  font-size: var(--fg2-fs-body);
  font-weight: 700;
}

.phub-sec h2 small {
  margin-left: 6px;
  color: var(--fg2-muted);
  font-weight: 500;
}

.phub-none {
  margin: 0;
  color: var(--fg2-muted);
}

.phub-row,
.phub-card {
  box-sizing: border-box;
  min-width: 0;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-control-surface);
  color: var(--fg2-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.phub-row {
  width: 100%;
  min-height: 48px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
}

.phub-text {
  flex: 1;
  min-width: 0;
}

.phub-text b,
.phub-text small {
  display: block;
  overflow-wrap: anywhere;
}

.phub-text small,
.phub-card small {
  color: var(--fg2-muted);
}

.phub-mark {
  flex: none;
  display: grid;
  color: var(--fg2-status-info-fg);
}

.phub-mark.is-warn {
  color: var(--fg2-status-warning-fg);
}

.phub-mark.is-bad {
  color: var(--fg2-status-danger-fg);
}

.phub-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.phub-card {
  display: grid;
  align-content: start;
  gap: 6px;
  padding: 12px;
}

.phub-card small {
  overflow-wrap: anywhere;
}

.phub-row:focus-visible,
.phub-card:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 2px;
}
</style>
