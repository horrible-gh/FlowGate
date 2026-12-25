<template>
  <nav ref="nav" class="subnav" :class="{ 'in-tab': inTab }" :style="inTab ? { '--nav-bar': `${modelessTaskbarHeight}px` } : undefined" :aria-label="t('gui.settings.title')">
    <RouterLink to="/settings" class="nav-home" :class="{ active: !current }" :aria-current="current ? undefined : 'page'">
      <SettingsIcon name="home" size="sm" />{{ t('gui.settings.nav_home') }}
    </RouterLink>
    <div v-if="scopes.length" class="nav-sep" />
    <div v-for="scope in scopes" :key="scope.key" class="scope" :class="{ open: scope.key === current }">
      <RouterLink :to="scope.to" class="scope-btn" :data-scope="scope.key">
        <span class="si" :class="`t-${scope.key}`"><SettingsIcon :name="scope.icon" size="sm" /></span>
        <span class="txt">
          <strong>{{ scope.label }}</strong>
          <small>{{ scope.sub }}</small>
        </span>
      </RouterLink>
      <div v-if="scope.key === current" class="scope-pages"><slot /></div>
    </div>
    <!-- A scope no menu offers (the retired Workspace views) still shows its own pages. -->
    <div v-if="current && !scopes.some((scope) => scope.key === current)" class="scope-pages"><slot /></div>
    <template v-if="inTab">
      <div class="nav-sep" />
      <div class="nav-about" data-testid="settings-about">
        <span>{{ t('gui.sidebar.version') }}<br />{{ t('gui.sidebar.build', { build: BUILD_STAMP }) }}</span>
        <button type="button" data-testid="settings-notices" @click="openLicenseWindow(LICENSE_PROJECT_TAB)">{{ t('gui.licenses.nav_title') }}</button>
      </div>
    </template>
  </nav>
</template>

<script setup lang="ts">
// The one navigation of Settings: Settings overview, then each settings
// scope the shared menu offers (../settingsMenu — My settings for everyone, Project / System for system
// administrators) as a heading with its reach, and under the scope being shown the page's own
// sub-navigation (the `default` slot: SettingsSubnav, the project picker …). A scope heading opens
// the first page of that scope. Nothing here loads data.
//
// In the workspace's Settings tab the app's Sidebar is not on the page, so the version and the open-source notices
// are at the end of this list, and the list scrolls on its own when the tab is too short for all of it.
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { modelessTaskbarHeight } from '@/core/overlay/modelessRegistry'
import { SETTINGS_PANE, usePane } from '@/core/overlay/panes'
import { LICENSE_PROJECT_TAB, openLicenseWindow } from '@/features/licenses'
import SettingsIcon from '../SettingsIcon.vue'
import type { SettingsIconName } from '../icons'
import { useSettingsMenu, type SettingsScopeKey } from '../settingsMenu'

defineProps<{
  /** The scope of the screen shown; null on the overview. */
  current: SettingsScopeKey | 'workspace' | null
}>()

const { t } = useI18n()
const menu = useSettingsMenu()
const BUILD_STAMP = __FG_GUI_BUILD__
const inTab = usePane() === SETTINGS_PANE
const nav = ref<HTMLElement | null>(null)

// Every screen draws its own list, so a list that scrolls starts at its top: bring the screen's own line into view.
onMounted(() => {
  if (inTab) nav.value?.querySelector('[aria-current="page"]')?.scrollIntoView?.({ block: 'nearest' })
})

const SCOPES: { key: SettingsScopeKey; icon: SettingsIconName }[] = [
  { key: 'me', icon: 'user' },
  { key: 'manage', icon: 'users' },
  { key: 'project', icon: 'folder' },
  { key: 'system', icon: 'server' },
]

const scopes = computed(() =>
  SCOPES.flatMap((scope) => {
    const first = menu.value.find((page) => page.scope === scope.key)
    return first
      ? [{ ...scope, label: t(`gui.settings.scope.${scope.key}`), sub: t(`gui.settings.scope_sub.${scope.key}`), to: first.path }]
      : []
  }),
)
</script>

<style scoped>
.subnav {
  border: 1px solid var(--fg2-theme-line-strong, #263d57);
  border-radius: var(--fg2-theme-r-box, 14px);
  background: var(--fg2-side, #0a1a2c);
  padding: 10px;
  position: sticky;
  top: 0;
}

/* As tall as the tab at most, with the frame's 22px above and 48px below: the list alone never makes the page scroll. */
.subnav.in-tab {
  max-height: calc(100vh - var(--nav-bar) - 70px);
  overflow-y: auto;
}

.nav-about {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 4px 12px;
  color: var(--fg2-theme-muted, #70869f);
  font-size: 11px;
  line-height: 1.5;
}

.nav-about span {
  min-width: 0;
  overflow-wrap: anywhere;
}

.nav-about button {
  flex: none;
  padding: 4px 0;
  border: 0;
  background: none;
  color: var(--fg2-accent, #54a2ff);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}

.nav-about button:hover {
  text-decoration: underline;
}

.nav-about button:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 2px;
}

.nav-home {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 11px 12px;
  border-radius: var(--fg2-theme-r, 9px);
  border: 1px solid transparent;
  color: var(--fg2-theme-text-2, #a9bdd2);
  font-weight: 700;
  font-size: 13px;
}

.nav-home:hover {
  background: var(--fg2-hover, #132b44);
  color: var(--fg2-theme-text, #e7f2ff);
}

.nav-home.active {
  background: var(--fg2-selected, #173a61);
  border-color: var(--fg2-accent, #265e9d);
  color: var(--fg2-theme-text, #e6f4ff);
}

.nav-sep {
  height: 1px;
  background: var(--fg2-theme-line, #1f3550);
  margin: 8px 4px;
}

.scope {
  margin-top: 2px;
}

.scope-btn {
  display: flex;
  align-items: center;
  gap: 11px;
  width: 100%;
  padding: 10px 11px;
  border-radius: var(--fg2-theme-r, 10px);
  border: 1px solid transparent;
  color: var(--fg2-theme-text-2, #a9bdd2);
  text-align: left;
}

.scope-btn:hover {
  background: var(--fg2-hover, #112840);
  color: var(--fg2-theme-text, #e7f2ff);
}

.scope.open .scope-btn {
  background: var(--fg2-theme-panel, #0f2440);
}

.scope-btn .si {
  width: 32px;
  height: 32px;
  border-radius: var(--fg2-theme-r, 9px);
  display: grid;
  place-items: center;
  border: 1px solid;
  flex: none;
}

.scope-btn .txt {
  min-width: 0;
}

.scope-btn strong {
  display: block;
  font-size: var(--fg2-theme-fs-body, 13.5px);
  color: var(--fg2-theme-text, #dbe9fa);
}

.scope-btn small {
  display: block;
  font-size: 11px;
  color: var(--fg2-theme-muted, #70869f);
  margin-top: 2px;
}

.t-me { color: var(--fg2-accent, #54a2ff); border-color: var(--fg2-theme-info-line, #296fb0); background: var(--fg2-theme-info-bg, #112f50); }
.t-manage { color: var(--fg2-theme-ok, #4fd1b0); border-color: var(--fg2-theme-ok-line, #2c7d6c); background: var(--fg2-theme-ok-bg, #10372f); }
.t-project { color: var(--fg2-theme-violet, #ad85ff); border-color: var(--fg2-theme-violet-line, #6650a9); background: var(--fg2-theme-violet-bg, #282047); }
.t-system { color: var(--fg2-theme-text-2, #9cbbdd); border-color: var(--fg2-theme-line-strong, #526e8a); background: var(--fg2-btn, #1a2b41); }

.scope-pages {
  padding: 4px 0 8px 14px;
  margin-left: 16px;
  border-left: 1px solid var(--fg2-theme-line-strong, #22405f);
}

@media (max-width: 780px) {
  .subnav {
    position: static;
  }

  .subnav.in-tab {
    max-height: none;
  }

  .scope-pages {
    margin-left: 0;
    padding-left: 0;
    border-left: 0;
  }
}
</style>
