<template>
  <aside class="gui-sidebar">
    <nav class="gui-sidebar-nav" :aria-label="t('gui.nav.aria')">
      <RouterLink v-for="item in APP_NAV_ITEMS" :key="item.key" :to="item.path" custom v-slot="{ href, navigate }">
        <a
          :href="href"
          class="gui-nav-item"
          :class="{ active: activeKey === item.key }"
          :aria-current="activeKey === item.key ? 'page' : undefined"
          :data-nav-key="item.key"
          @click="onNavClick(item, navigate, $event)"
        >
          <span class="gui-nav-icon" :style="{ color: item.accent }"><NavGlyph :name="item.glyph" /></span>
          <span class="gui-nav-text">
            <span class="gui-nav-title">{{ t(`gui.nav.${item.key}.title`) }}</span>
            <span class="gui-nav-sub">{{ t(`gui.nav.${item.key}.sub`) }}</span>
          </span>
        </a>
      </RouterLink>
    </nav>

    <div class="gui-sidebar-bottom">
      <!-- one item shaped like the other menu entries; it opens the license window on its whole-product tab. -->
      <button type="button" class="gui-nav-item gui-notices-item" data-nav-key="notices" @click="openLicenseWindow(LICENSE_PROJECT_TAB)">
        <span class="gui-nav-icon gui-notices-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M6 3h9l4 4v14H6z" /><path d="M14 3v5h5M9 13h7M9 17h5" /></svg>
        </span>
        <span class="gui-nav-text">
          <span class="gui-nav-title gui-notices-title">{{ t('gui.licenses.nav_title') }}</span>
        </span>
      </button>
      <Button variant="ghost" size="lg" class="gui-help" @click="help.open('home')">
        <span class="gui-help-mark" aria-hidden="true">?</span>
        <span>{{ t('gui.sidebar.help') }}</span>
        <LineIcon name="external" class="gui-help-external" />
      </Button>
      <div class="gui-version">
        {{ t('gui.sidebar.version') }}<br />{{ t('gui.sidebar.build', { build: BUILD_STAMP }) }}
      </div>
    </div>
    <ToastHost :toasts="helpToasts" :dismiss-label="t('gui.common.close')" placement="top" @dismiss="help.dismissToast" />
  </aside>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink, useRoute } from 'vue-router'
import Button from '@/components/ui/Button.vue'
import LineIcon from '@/components/ui/LineIcon.vue'
import ToastHost from '@/components/ui/ToastHost.vue'
import { LICENSE_PROJECT_TAB, openLicenseWindow } from '@/features/licenses'
import { useProjectStore } from '@/features/project'
import { useHelpOpener } from '../help/useHelpOpener'
import { APP_NAV_ITEMS, type AppNavItem, type AppNavKey } from '../navigation'
import NavGlyph from './NavGlyph.vue'

const { t } = useI18n()
const route = useRoute()
const projectStore = useProjectStore()
const help = useHelpOpener()
const helpToasts = help.toasts

// Build date injected by vite.config.ts `define` — the real build, not a hand-kept string.
const BUILD_STAMP = __FG_GUI_BUILD__

// Active state follows the router: each screen route carries meta.navKey, so a
// deeper path such as /app/projects/x still highlights its section, and an unknown /app/*
// path highlights nothing.
const activeKey = computed(() => (route.meta.navKey as AppNavKey | undefined) ?? null)

// A plain, unmodified left click — the same check vue-router's own <RouterLink> click
// handler performs before calling preventDefault(). Anything else (ctrl/meta/shift/alt,
// a non-primary button) must fall through to the native <a href> so opening the /projects
// placeholder in a new tab still works.
function isPlainClick(event: MouseEvent): boolean {
  return (
    event.button === 0 &&
    !event.metaKey &&
    !event.altKey &&
    !event.ctrlKey &&
    !event.shiftKey &&
    !event.defaultPrevented
  )
}

// Project has its own Dialog, not a routed /projects screen. Clicking
// this entry must keep the current route and open the single Project Dialog through the
// feature's public interface — not navigate to the /projects "Coming soon"
// placeholder that still exists underneath for direct/deep links.
function onNavClick(item: AppNavItem, navigate: (e: MouseEvent) => void, event: MouseEvent): void {
  if (item.key === 'projects' && isPlainClick(event)) {
    event.preventDefault()
    projectStore.openDialog()
    return
  }
  navigate(event)
}
</script>

<style scoped>
.gui-sidebar {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  padding: 24px 18px 20px;
  border-right: 1px solid var(--fg2-line);
  background: linear-gradient(180deg, rgba(8, 18, 30, 0.95), rgba(8, 17, 28, 0.88));
}

.gui-sidebar-nav {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.gui-nav-item {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
  padding: 13px 14px;
  border-radius: 8px;
  color: #e6eef8;
  transition: 0.16s ease;
}

.gui-nav-item:hover {
  background: rgba(255, 255, 255, 0.035);
}

.gui-nav-item.active {
  background: linear-gradient(90deg, rgba(57, 114, 183, 0.38), rgba(44, 82, 128, 0.24));
  border: 1px solid rgba(86, 155, 235, 0.18);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.03);
}

.gui-nav-icon {
  width: 32px;
  height: 32px;
  flex: 0 0 32px;
  display: grid;
  place-items: center;
}

.gui-nav-icon svg {
  width: 28px;
  height: 28px;
}

.gui-nav-text {
  display: block;
  min-width: 0;
}

.gui-nav-title,
.gui-nav-sub {
  display: block;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.gui-nav-title {
  font-weight: 750;
  font-size: 15px;
}

.gui-nav-sub {
  margin-top: 3px;
  font-size: 11px;
  color: var(--fg2-muted);
}

.gui-sidebar-bottom {
  margin-top: auto;
  padding-top: 18px;
  border-top: 1px solid var(--fg2-line);
}

/* Open source notices: the menu entry look as a button (no browser button frame or font), a title without a sub line. */
.gui-notices-item {
  width: 100%;
  gap: 12px;
  margin-bottom: 4px;
  padding: 10px 12px;
  border: 0;
  background: none;
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.gui-notices-item:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 2px;
}

.gui-notices-icon {
  width: 24px;
  height: 24px;
  flex-basis: 24px;
  color: #94a3b8;
}

.gui-notices-icon svg {
  width: 20px;
  height: 20px;
}

.gui-notices-title {
  font-size: 14px;
  font-weight: 500;
  color: #c7d5e6;
}

.gui-help {
  width: 100%;
  display: flex;
  justify-content: flex-start;
  gap: 12px;
  align-items: center;
  padding: 10px 12px;
  border: 0;
  background: none;
  color: #c7d5e6;
  font-size: 14px;
  text-align: left;
}

/* Button's own `.ui-btn` weight (650) would make this bolder than the notices entry above it.
   The combined selector guarantees the override wins regardless of build order. */
.gui-help.ui-btn {
  font-weight: normal;
}

.gui-help :deep(.ui-btn-content) {
  flex: 1;
  gap: 12px;
}

.gui-help-external {
  margin-left: auto;
  color: var(--fg2-muted);
}

.gui-help-mark {
  width: 24px;
  height: 24px;
  flex: 0 0 24px;
  display: grid;
  place-items: center;
  border: 1px solid #8fa4bd;
  border-radius: 50%;
}

.gui-version {
  padding: 18px 12px 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--fg2-muted);
}

/* The mockup hides the sidebar below 760px, which would leave no way to navigate
   . Instead it collapses into a horizontally scrollable strip of titles. */
@media (max-width: 760px) {
  .gui-sidebar {
    flex-direction: row;
    overflow-x: auto;
    overflow-y: hidden;
    padding: 8px 12px;
    border-right: 0;
    border-bottom: 1px solid var(--fg2-line);
  }

  .gui-sidebar-nav {
    flex-direction: row;
  }

  .gui-nav-item {
    flex: 0 0 auto;
    gap: 8px;
    padding: 8px 12px;
  }

  .gui-nav-icon {
    width: 22px;
    height: 22px;
    flex-basis: 22px;
  }

  .gui-nav-icon svg {
    width: 20px;
    height: 20px;
  }

  .gui-nav-sub,
  .gui-help,
  .gui-version {
    display: none;
  }

  /* The bottom group keeps only Open source notices, as one more entry of the scrolling strip. */
  .gui-sidebar-bottom {
    display: flex;
    flex: 0 0 auto;
    margin-top: 0;
    padding-top: 0;
    border-top: 0;
  }

  .gui-notices-item {
    width: auto;
    margin-bottom: 0;
    padding: 8px 12px;
    gap: 8px;
  }
}
</style>
