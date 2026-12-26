<template>
  <div class="settings-hub">
    <div class="fgs-layout">
      <SettingsNav :current="null" />
      <main class="fgs-content">
        <section class="fgs-panel" data-panel="hub">
          <div class="fgs-phead">
            <span class="fgs-tico"><SettingsIcon name="gear" size="lg" /></span>
            <div class="fgs-ptitle">
              <h2>{{ t('gui.settings.title') }}</h2>
              <p>{{ t('gui.settings.hub.sub') }}</p>
            </div>
          </div>

          <div class="fgs-panel-body">
            <Alert
              v-if="notice === 'admin_only' || notice === 'no_permission'"
              class="hub-notice"
              tone="warning"
              dismissible
              :dismiss-label="t('gui.settings.notice_close')"
              data-testid="settings-access-notice"
              @dismiss="clearNotice"
            >
              {{ notice === 'no_permission' ? t('gui.settings.access_denied_permission') : t('gui.settings.access_denied') }}
            </Alert>

            <!-- Needs attention (system administrators): one GET /system/agents; open System Agents to fix the state -->
            <div v-if="showAttention" class="fgs-sec" data-testid="hub-attention">
              <div class="fgs-sec-head">
                <h3>{{ t('gui.settings.hub.attention') }} <span v-if="attention.length" class="count">{{ t('gui.settings.hub.attention_count', { n: attention.length }) }}</span></h3>
              </div>
              <ErrorState v-if="attentionError" compact :title="t('gui.settings.hub.attention_failed')" :message="attentionError" data-testid="hub-attention-error">
                <template #action>
                  <Button variant="secondary" @click="loadAttention">{{ t('gui.common.retry') }}</Button>
                </template>
              </ErrorState>
              <LoadingState v-else-if="!agentList" inline size="sm" :label="t('gui.common.loading')" />
              <div v-else-if="attention.length" class="attn">
                <div v-for="item in attention" :key="item.key" class="attn-item" :data-attention="item.id">
                  <div class="attn-ic" :class="item.tone"><SettingsIcon :name="item.icon" size="sm" /></div>
                  <div class="grow">
                    <strong>{{ item.title }}</strong>
                    <small>{{ item.sub }}</small>
                  </div>
                  <button type="button" class="fgs-btn sm" data-testid="hub-attention-go" @click="openAgent(item.id)">{{ t('gui.settings.hub.attention_go') }}</button>
                </div>
              </div>
              <div v-else class="fgs-rows">
                <div class="fgs-empty" data-testid="hub-attention-empty">
                  <strong>{{ t('gui.settings.hub.attention_empty') }}</strong>{{ t('gui.settings.hub.attention_empty_hint') }}
                </div>
              </div>
            </div>

            <div v-if="cards.length" class="fgs-sec">
              <div class="fgs-sec-head"><h3>{{ t('gui.settings.hub.section') }}</h3></div>
              <div class="hub-grid">
                <article v-for="card in cards" :key="card.key" class="hub-card" :data-scope-card="card.key">
                  <div class="top">
                    <div class="ci" :class="`t-${card.key}`"><SettingsIcon :name="card.icon" size="lg" /></div>
                    <div>
                      <h3>{{ card.title }}</h3>
                      <div class="s">{{ card.sub }}</div>
                    </div>
                  </div>
                  <div class="links">
                    <span v-for="tag in card.tags" :key="tag" class="tag">{{ tag }}</span>
                  </div>
                  <RouterLink :to="card.to" class="foot">{{ t('gui.settings.hub.open') }} <SettingsIcon name="chev" size="sm" /></RouterLink>
                </article>
              </div>
            </div>
            <EmptyState v-else :title="t('gui.settings.hub.empty')" data-testid="settings-hub-empty" />
          </div>
        </section>
      </main>
    </div>
  </div>
</template>

<script setup lang="ts">
// Settings overview: the settings
// navigation and one card per settings scope — My settings / Project / System — built from the shared
// settings menu (../settingsMenu). A card shows only when at least one of its screens is registered
// and allowed: Project and System for a system administrator once /auth/me has answered. Its tags
// name exactly those screens and the card opens the first one; there are no "준비 중" or disabled
// cards, and Workspace is gone. A refused settings URL lands here with a notice.
// Confirmation required (mockup ⑩): for a system administrator only, the overview reads GET /system/agents once
// and lists the Agents that need a look (waiting for enrollment, refused, offline, a capability
// allowed but not reported); Confirm opens that Agent in System Agent. Anyone else's overview sends
// nothing. An answer that arrives after leaving, or after the administrator role went, is dropped.
// What it shows comes from ../components/useSettingsHub, shared with the phone's first settings screen.
import { RouterLink } from 'vue-router'
import { useI18n } from 'vue-i18n'
import Alert from '@/components/ui/Alert.vue'
import Button from '@/components/ui/Button.vue'
import EmptyState from '@/components/ui/EmptyState.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import SettingsIcon from '../SettingsIcon.vue'
import SettingsNav from '../components/SettingsNav.vue'
import { useSettingsHub } from '../components/useSettingsHub'
import '../settings.css'

const { t } = useI18n()
const { notice, clearNotice, showAttention, agentList, attentionError, loadAttention, attention, openAgent, cards } = useSettingsHub()
</script>

<style scoped>
.settings-hub {
  height: 100%;
  min-height: 0;
  overflow-y: auto;
  padding: 22px 28px 48px;
}

.fgs-content {
  min-width: 0;
}

.hub-notice {
  margin-bottom: 18px;
}

.fgs-sec-head .count {
  font-size: 12px;
  font-weight: 500;
  color: var(--fg2-theme-muted, #70869f);
}

.attn {
  border: 1px solid var(--fg2-theme-line-strong, #263d57);
  border-radius: 12px;
  overflow: hidden;
}

.attn-item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--fg2-theme-line, #22384f);
  background: var(--fg2-theme-panel, #0d2035);
}

.attn-item:last-child {
  border-bottom: 0;
}

.attn-item .grow {
  flex: 1;
  min-width: 0;
}

.attn-item strong {
  font-size: 13px;
  display: block;
}

.attn-item small {
  font-size: 12px;
  color: var(--fg2-theme-muted, #94a8c0);
}

.attn-ic {
  width: 30px;
  height: 30px;
  border-radius: 8px;
  display: grid;
  place-items: center;
  flex: none;
}

.attn-ic.warn { background: var(--fg2-theme-warn-bg, #382e1f); color: var(--fg2-theme-warn, #f2be55); }
.attn-ic.bad { background: var(--fg2-theme-danger-bg, #341e2a); color: var(--fg2-theme-danger, #fb7a80); }
.attn-ic.info { background: var(--fg2-theme-info-bg, #132c44); color: var(--fg2-accent, #8cbdff); }

.hub-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
  gap: 14px;
}

.hub-card {
  position: relative;
  padding: 20px 22px;
  border: 1px solid var(--fg2-theme-line-strong, #263d57);
  border-radius: var(--fg2-theme-r-box, 15px);
  background: linear-gradient(138deg, var(--fg2-theme-panel, #0d1f36) 0%, var(--fg2-theme-panel, #0a192b) 95%);
  display: flex;
  flex-direction: column;
  gap: 12px;
  transition: border-color 0.13s, background 0.13s;
}

.hub-card:hover {
  border-color: var(--fg2-field-line, #54789c);
  background: linear-gradient(138deg, var(--fg2-hover, #132b47) 0%, var(--fg2-hover, #0b1b2e) 95%);
}

.hub-card .top {
  display: flex;
  align-items: center;
  gap: 13px;
}

.hub-card .ci {
  width: 46px;
  height: 46px;
  border-radius: 12px;
  display: grid;
  place-items: center;
  border: 1px solid;
  flex: none;
}

.t-me { color: var(--fg2-accent, #54a2ff); border-color: var(--fg2-theme-info-line, #296fb0); background: var(--fg2-theme-info-bg, #112f50); }
.t-manage { color: var(--fg2-theme-ok, #4fd1b0); border-color: var(--fg2-theme-ok-line, #2c7d6c); background: var(--fg2-theme-ok-bg, #10372f); }
.t-project { color: var(--fg2-theme-violet, #ad85ff); border-color: var(--fg2-theme-violet-line, #6650a9); background: var(--fg2-theme-violet-bg, #282047); }
.t-system { color: var(--fg2-theme-text-2, #9cbbdd); border-color: var(--fg2-theme-line-strong, #526e8a); background: var(--fg2-btn, #1a2b41); }

.hub-card h3 {
  font-size: var(--fg2-theme-fs-title, 17px);
  margin: 0 0 3px;
  letter-spacing: -0.4px;
}

.hub-card .s {
  font-size: 12px;
  color: var(--fg2-theme-muted, #94a8c0);
}

.hub-card .links {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.hub-card .tag {
  border: 1px solid var(--fg2-theme-line-strong, #314762);
  background: var(--fg2-btn, #0c2136);
  padding: 3px 9px;
  border-radius: 99px;
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  color: var(--fg2-theme-text-2, #b1c3d8);
}

/* The whole card opens its first screen; the link is the one control. */
.hub-card .foot {
  font-size: 12px;
  color: var(--fg2-theme-text-2, #8fb3d8);
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.hub-card .foot::after {
  content: '';
  position: absolute;
  inset: 0;
  border-radius: var(--fg2-theme-r-box, 15px);
}
</style>
