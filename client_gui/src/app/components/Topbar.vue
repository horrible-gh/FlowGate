<template>
  <header class="app-header gui-topbar">
    <RouterLink to="/" class="gui-brand" :aria-label="t('gui.brand.home_aria')">
      <span class="gui-brandmark" aria-hidden="true"><i></i><i></i><i></i></span>
      <span class="gui-brand-text">
        <span class="gui-brand-title">{{ PRODUCT_NAME }}</span>
        <span class="gui-brand-sub">{{ t('gui.brand.tagline') }}</span>
      </span>
    </RouterLink>

    <div class="gui-user-area">
      <IconButton
        class="gui-bell"
        size="sm"
        variant="ghost"
        disabled
        :label="t('gui.topbar.notifications_aria')"
        :title="t('gui.topbar.notifications_aria')"
      >
        <NavGlyph name="bell" :stroke-width="1.6" />
      </IconButton>
      <AccountMenu class="gui-account" menu-id="topbar-account-menu">
        <template #trigger="{ attrs, toggle, openFromKey, initial, user: account }">
          <button
            v-bind="attrs"
            type="button"
            class="gui-user"
            :aria-label="t('gui.designer.top.header.user', { name: account.username })"
            data-test="topbar-user"
            @keydown.down.prevent="openFromKey()"
            @click="toggle()"
          >
            <span class="gui-avatar" aria-hidden="true">{{ initial }}</span>
            <span class="gui-user-meta">
              <span class="gui-user-name" :title="account.username">{{ account.username }}</span>
              <span class="gui-user-sub">{{ roleLabel }}</span>
            </span>
            <LineIcon :name="triggerChevron" class="gui-user-chevron" />
          </button>
        </template>
      </AccountMenu>
    </div>
  </header>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import AccountMenu from '@/core/auth/AccountMenu.vue'
import { systemRole } from '@shared/permissions/capabilities'
import { PRODUCT_NAME } from '@shared/productName'
import IconButton from '@/components/ui/IconButton.vue'
import LineIcon, { type LineIconName } from '@/components/ui/LineIcon.vue'
import NavGlyph from './NavGlyph.vue'

const { t } = useI18n()

const roleLabel = computed(() =>
  // A label for the role the server reported in /auth/me's capabilities — not a permission check.
  systemRole() === 'system_admin' ? t('gui.topbar.user_role_admin') : t('gui.topbar.user_role_member'),
)

// The trigger's open/close chevron, typed against LineIcon's icon set.
const triggerChevron: LineIconName = 'chevron-down'
</script>

<style scoped>
.gui-topbar {
  display: grid;
  grid-template-columns: var(--fg2-sidebar-w) minmax(0, 1fr);
  align-items: center;
  min-width: 0;
  border-bottom: 1px solid var(--fg2-line);
  background: rgba(5, 12, 20, 0.72);
  backdrop-filter: blur(16px);
  /* backdrop-filter makes the Topbar its own stacking context, so the account menu that drops
     out of it is painted only as high as the Topbar itself: keep the Topbar above the Sidebar
     and the page body (same stacking idea as the sticky header under 1120px, which uses 20).
     Modal / modeless windows use 10000+ (core/overlay/zIndex.ts). */
  position: relative;
  z-index: 30;
}

.gui-brand {
  display: flex;
  gap: 14px;
  align-items: center;
  min-width: 0;
  padding-left: 24px;
}

.gui-brandmark {
  width: 28px;
  height: 38px;
  flex: 0 0 28px;
  display: flex;
  gap: 4px;
  align-items: flex-end;
}

.gui-brandmark i {
  display: block;
  width: 6px;
  border-radius: 2px 2px 0 0;
  background: linear-gradient(180deg, #5eb4ff, #3d8cff);
  box-shadow: 0 0 16px rgba(75, 163, 255, 0.25);
}

.gui-brandmark i:nth-child(1) {
  height: 16px;
}

.gui-brandmark i:nth-child(2) {
  height: 30px;
}

.gui-brandmark i:nth-child(3) {
  height: 38px;
}

.gui-brand-text {
  display: block;
  min-width: 0;
}

.gui-brand-title {
  display: block;
  font-weight: 800;
  font-size: 24px;
  line-height: 1.1;
}

.gui-brand-sub {
  display: block;
  margin-top: 5px;
  font-size: 12px;
  color: var(--fg2-muted);
  letter-spacing: 0;
}

.gui-user-area {
  height: 100%;
  min-width: 300px;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 18px;
  padding: 0 28px 0 8px;
}

.gui-bell {
  position: relative;
  width: 24px;
  height: 24px;
  flex: 0 0 24px;
  padding: 0;
  border: 0;
  background: none;
  color: #b8c6d8;
  cursor: not-allowed;
}

/* IconButton's own `.ui-icon-btn--sm`/`:disabled` rules (size 28x28, dimmed opacity) would
   otherwise win over the plain `.gui-bell` selector above on specificity or build-order
   grounds. Pin size and opacity back to HEAD's baseline (24x24, never dimmed) explicitly. */
.gui-bell.ui-icon-btn {
  width: 24px;
  height: 24px;
}

.gui-bell.ui-icon-btn:disabled {
  opacity: 1;
}

.gui-bell svg {
  width: 24px;
  height: 24px;
}

.gui-user {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
  margin: 0;
  padding: 4px 8px 4px 4px;
  border: 0;
  border-radius: 10px;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.gui-user:hover,
.gui-user[aria-expanded='true'] {
  background: rgba(124, 192, 255, 0.08);
}

.gui-user:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 2px;
}

.gui-user-chevron {
  flex: 0 0 14px;
  width: 14px;
  height: 14px;
  color: var(--fg2-muted);
}

.gui-account {
  position: relative;
  min-width: 0;
}

/* Was a plain <div>; as a <button> it drops the browser's button chrome and keeps the look. */
.gui-user {
  margin: 0;
  padding: 0;
  border: 0;
  background: none;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.gui-user:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 4px;
  border-radius: 24px;
}

.gui-user-chevron {
  flex: 0 0 14px;
  width: 14px;
  height: 14px;
  color: var(--fg2-text-3);
}

.gui-avatar {
  width: 42px;
  height: 42px;
  flex: 0 0 42px;
  display: grid;
  place-items: center;
  border-radius: 50%;
  border: 1px solid rgba(255, 255, 255, 0.06);
  background: linear-gradient(145deg, #52647b, #2f3d50);
  font-size: 20px;
}

.gui-user-meta {
  display: block;
  min-width: 96px;
  max-width: 160px;
}

.gui-user-name,
.gui-user-sub {
  display: block;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.gui-user-name {
  font-size: 14px;
}

.gui-user-sub {
  margin-top: 3px;
  font-size: 12px;
  color: var(--fg2-muted);
}

@media (max-width: 1120px) {
  .gui-topbar {
    position: sticky;
    top: 0;
  }

  .gui-user-area {
    min-width: 0;
    gap: 14px;
    padding-right: 20px;
  }
}

@media (max-width: 760px) {
  .gui-topbar {
    grid-template-columns: minmax(0, 1fr) auto;
  }

  .gui-brand {
    padding-left: 16px;
  }

  .gui-user-meta {
    display: none;
  }

  .gui-user-area {
    padding-right: 16px;
  }
}
</style>
