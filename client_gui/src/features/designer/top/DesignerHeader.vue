<template>
  <!-- Designer Header: brand, notification entry on the
       left, the search assist in the middle, language / settings / user on the right.
       The side groups never shrink below their content; the search takes what is left
       (up to 680px), and narrow windows switch the side groups to a compact form.
       Notifications are connected through the Shell; settings and the user button emit commands. The language switch is the existing shared
       contract (vue-i18n locale + `preferred_locale`, as v0.1's switches do). -->
  <div class="designer-header" data-test="designer-header">
    <div class="designer-header-left">
      <div class="designer-header-brand" data-test="designer-header-brand">
        <span class="designer-header-logo" aria-hidden="true">FG</span>
        <span class="designer-header-product" data-test="designer-header-product">{{ brandName }} <span>Designer</span></span>
      </div>
      <div class="designer-header-actions">
        <!-- while an AI works in a Flow of the project (an open Flow's run read: its
             executions, or an AI holding a card's question; any Flow: the project-wide read every viewer gets) the bell
             carries a progress mark — a spinning arc beside the "New activity" colour, named in its label. -->
        <button
          type="button"
          class="designer-header-btn is-icon"
          :class="{ 'has-unseen': badge, 'is-ai-running': activity.active }"
          :aria-label="bellLabel"
          :title="bellLabel"
          ref="notificationAnchor"
          :aria-expanded="notificationsOpen"
          aria-haspopup="dialog"
          :aria-controls="notificationsOpen ? 'designer-notifications' : undefined"
          data-test="designer-header-notifications"
          :data-ai-running="activity.active ? 'true' : undefined"
          @click="emit('command', 'header.notifications')"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9" />
            <path d="M10 21h4" />
          </svg>
          <span v-if="activity.active" class="designer-header-progress" aria-hidden="true" data-test="designer-header-ai-progress" />
        </button>
        <DesignerNotifications v-if="notificationsOpen" :project-id="notificationProjectId" :project="notificationProject" :anchor="notificationAnchor" :qa-responders="activity.qaResponders" @close="emit('close-notifications')" />
        <NotificationAiDetailHost :project-id="notificationProjectId" />
      </div>
    </div>

    <div class="designer-header-search">
      <GlobalSearch @search="emit('search', $event)" />
    </div>

    <div class="designer-header-right">
      <div class="designer-header-locale" role="group" :aria-label="t('gui.designer.top.header.locale')" data-test="designer-header-locale">
        <button
          v-for="code in DESIGNER_LOCALES"
          :key="code"
          type="button"
          :class="{ 'is-on': locale === code }"
          :aria-pressed="locale === code ? 'true' : 'false'"
          :data-locale="code"
          @click="setLocale(code)"
        >
          {{ code.toUpperCase() }}
        </button>
      </div>
      <!-- The account menu is the shared core/auth AccountMenu, also used by
           the main screen Topbar; this Header only draws its trigger. -->
      <AccountMenu ref="accountMenu" menu-id="designer-account-menu">
        <template #trigger="{ attrs, toggle, openFromKey, initial, user: account }">
          <button
            v-bind="attrs"
            type="button"
            class="designer-header-user"
            :aria-label="t('gui.designer.top.header.user', { name: account.username })"
            data-test="designer-header-user"
            @keydown.down.prevent="openFromKey()"
            @click="emit('command', 'header.user'); toggle()"
          >
            <span class="designer-header-avatar" aria-hidden="true">{{ initial }}</span>
            <b class="designer-header-label">{{ account.username }}</b>
            <LineIcon name="chevron-down" class="designer-header-chevron" />
          </button>
        </template>
      </AccountMenu>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useNotificationBadge } from '@/features/notifications/useNotificationBadge'
import { mergeFlowAiActivity, NO_FLOW_AI_ACTIVITY, type FlowAiActivity } from '@/features/notifications/flowAiActivity'
import { useProjectFlowActivity } from '@/features/notifications/useProjectFlowActivity'
import DesignerNotifications from '@/features/notifications/DesignerNotifications.vue'
import NotificationAiDetailHost from '@/features/notifications/NotificationAiDetailHost.vue'
import type { ExplorerProject } from '@/features/project/explorer/projectExplorerTree'
import { useI18n } from 'vue-i18n'
import AccountMenu from '@/core/auth/AccountMenu.vue'
import { PRODUCT_NAME } from '@shared/productName'
import GlobalSearch from './GlobalSearch.vue'
import LineIcon from '@/components/ui/LineIcon.vue'
import { DESIGNER_LOCALES, type DesignerLocale, type DesignerSearchRequest, type DesignerTopCommand } from './designerTop'

const props = withDefaults(
  defineProps<{ projectName?: string | null; notificationsOpen?: boolean; notificationProjectId?: string | null; notificationProject?: ExplorerProject | null; flowActivity?: FlowAiActivity }>(),
  { projectName: null, notificationsOpen: false, notificationProjectId: null, notificationProject: null, flowActivity: () => NO_FLOW_AI_ACTIVITY },
)
// the open tab's Project as `ToolHub · Designer`; with no Project the product name as before (`FlowGate Designer`).
const brandName = computed(() => props.projectName ? `${props.projectName} ·` : PRODUCT_NAME)
const badge = useNotificationBadge(() => props.notificationProjectId, () => props.notificationProject, () => props.notificationsOpen)
const notificationAnchor = ref<HTMLElement | null>(null)

const emit = defineEmits<{
  'close-notifications': []
  command: [command: DesignerTopCommand]
  search: [request: DesignerSearchRequest]
}>()

const { t, locale } = useI18n()
// the open Flows' run reads (`flowActivity`) joined with the project-wide read, so a Flow this person has
// not opened still shows its working AI and its "<card name> · Q Answer" rows (whoever may read the project sees them).
const projectActivity = useProjectFlowActivity(() => props.notificationProjectId)
const activity = computed(() => mergeFlowAiActivity(props.flowActivity, projectActivity.value,
  new Map(props.notificationProject?.groups.flatMap((group) => group.flows.map((flow) => [flow.id, flow.name] as const)) ?? [])))
// the bell's name says an AI works in a Flow while the progress mark shows.
const bellLabel = computed(() => activity.value.active
  ? `${t('gui.designer.top.header.notifications')} · ${t('gui.designer.top.bell_ai_running')}`
  : t('gui.designer.top.header.notifications'))
// The shared account menu; the Header closes it when the notification panel opens.
const accountMenu = ref<InstanceType<typeof AccountMenu> | null>(null)
watch(() => props.notificationsOpen, (open) => { if (open) accountMenu.value?.close() })

function setLocale(code: DesignerLocale) {
  locale.value = code
  localStorage.setItem('preferred_locale', code)
}
</script>

<style scoped>
.designer-header-btn .designer-header-icon { width: 15px; height: 15px; }
.designer-header-user .designer-header-chevron { width: 14px; height: 14px; color: var(--fg2-text-3); }

.designer-header {
  display: grid;
  /* Side columns are at least as wide as their content, so the brand / notification
     group and the language / settings / user group never run under the search. The search
     keeps its 680px cap on wide screens and gives way first on medium ones. */
  grid-template-columns: minmax(max-content, 1fr) minmax(220px, 680px) minmax(max-content, 1fr);
  gap: 14px;
  align-items: center;
  height: 100%;
  min-width: 0;
  padding: 0 16px;
  box-sizing: border-box;
  border-bottom: 1px solid var(--fg2-line);
  background: var(--fg2-bar, #0a1729);
}

.designer-header-left,
.designer-header-right,
.designer-header-search {
  display: flex;
  align-items: center;
  min-width: 0;
}

.designer-header-right {
  justify-content: flex-end;
  gap: 9px;
}

.designer-header-search {
  justify-content: center;
}

.designer-header-brand {
  display: flex;
  flex: none;
  align-items: center;
  gap: 10px;
}

.designer-header-logo {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 7px;
  background: linear-gradient(145deg, #347cf5, #225cd0);
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.4);
  color: #fff;
  font-size: 13px;
  font-weight: 900;
}

.designer-header-product {
  color: var(--fg2-text);
  font-size: 17px;
  font-weight: 760;
  white-space: nowrap;
}

.designer-header-product span {
  margin-left: 5px;
  color: var(--fg2-accent, #65a4ff);
  font-weight: 600;
}

.designer-header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-left: 34px;
  padding-left: 20px;
  border-left: 1px solid var(--fg2-line);
}

.designer-header-btn {
  display: inline-flex;
  flex: none;
  align-items: center;
  gap: 7px;
  height: 34px;
  padding: 0 11px;
  border: 1px solid var(--fg2-field-line, var(--fg2-line-strong));
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-btn, #10213a);
  color: #d6e3f1;
  font: inherit;
  font-size: 12px;
  white-space: nowrap;
  cursor: pointer;
}

.designer-header-btn:hover {
  background: var(--fg2-hover, #142946);
}

.designer-header-btn.is-icon {
  justify-content: center;
  min-width: 36px;
  padding: 0 9px;
}

.designer-header-btn.has-unseen { color: var(--fg2-orange); }

/* an AI works in an open Flow — a small spinning arc at the bell's corner (static with reduced motion). */
.designer-header-btn.is-ai-running { position: relative; }
.designer-header-progress {
  position: absolute;
  top: 3px;
  right: 3px;
  width: 9px;
  height: 9px;
  box-sizing: border-box;
  border: 2px solid color-mix(in srgb, var(--fg2-accent, #4ba3ff) 25%, transparent);
  border-top-color: var(--fg2-blue);
  border-radius: 50%;
  animation: designer-header-progress-spin 0.9s linear infinite;
}
@keyframes designer-header-progress-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) {
  .designer-header-progress { animation: none; border-color: var(--fg2-blue); }
}

.designer-header-btn.is-icon svg {
  display: block;
  width: 17px;
  height: 17px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.8;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.designer-header-locale {
  display: flex;
  flex: none;
  height: 34px;
  overflow: hidden;
  border: 1px solid var(--fg2-field-line, var(--fg2-line-strong));
  border-radius: var(--fg2-control-radius-sm);
}

.designer-header-locale button {
  width: 38px;
  border: 0;
  border-right: 1px solid var(--fg2-line);
  background: var(--fg2-btn, #0c1b2f);
  color: #899db5;
  font: inherit;
  font-size: 11px;
  cursor: pointer;
}

.designer-header-locale button:last-child {
  border-right: 0;
}

.designer-header-locale button.is-on {
  background: var(--fg2-selected, #142d4c);
  color: #fff;
  font-weight: 700;
}

.designer-header-user {
  display: flex;
  flex: none;
  align-items: center;
  gap: 7px;
  min-width: 0;
  padding: 0 4px;
  border: 0;
  background: transparent;
  color: var(--fg2-text);
  font: inherit;
  cursor: pointer;
}

.designer-header-user b {
  max-width: 120px;
  overflow: hidden;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.designer-header-avatar {
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  border-radius: 50%;
  background: #2563eb;
  font-size: 12px;
  font-weight: 800;
}

/* Compact form for medium-narrow windows: tighter separators, and the settings / user
   labels are hidden visually only (they stay the buttons' accessible names). */
@media (max-width: 1199px) {
  .designer-header {
    gap: 10px;
    padding: 0 12px;
  }

  .designer-header-actions {
    margin-left: 14px;
    padding-left: 12px;
  }

  .designer-header-right {
    gap: 6px;
  }

  .designer-header-label {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0 0 0 0);
    white-space: nowrap;
  }
}

.designer-header-btn:focus-visible,
.designer-header-locale button:focus-visible,
.designer-header-user:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 2px;
}

/* FlowGate theme (theme.css): its sizes, corners and the colours whose names every theme has. */
:where(:root[data-flowgate-theme]) .designer-header-logo { border-radius: 8px; box-shadow: none; }
:where(:root[data-flowgate-theme]) .designer-header-product { font-size: 16px; }
:where(:root[data-flowgate-theme]) .designer-header-btn { color: var(--fg2-text-2); }
:where(:root[data-flowgate-theme]) .designer-header-btn:hover { color: var(--fg2-text); }
:where(:root[data-flowgate-theme]) .designer-header-btn.has-unseen { color: var(--fg2-status-warning-fg); }
:where(:root[data-flowgate-theme]) .designer-header-locale button { color: var(--fg2-muted); }
:where(:root[data-flowgate-theme]) .designer-header-locale button.is-on { color: var(--fg2-text); }
:where(:root[data-flowgate-theme]) .designer-header-avatar { background: color-mix(in srgb, var(--fg2-accent, #6eb4ff) 40%, var(--fg2-btn)); }
</style>
