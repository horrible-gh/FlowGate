<template>
  <header class="app-header gui-topbar">
    <RouterLink to="/" class="gui-brand" :aria-label="t('gui.brand.home_aria')">
      <span class="gui-brandmark" aria-hidden="true"><i></i><i></i><i></i></span>
      <span class="gui-brand-text">
        <span class="gui-brand-title">{{ PRODUCT_NAME }}</span>
        <span class="gui-brand-sub">{{ t('gui.brand.tagline') }}</span>
      </span>
    </RouterLink>

    <!-- Search is a visual shell only: there is no search feature yet, so the
         field is disabled and says so instead of pretending to search. -->
    <div class="gui-search-wrap">
      <div class="gui-search" role="search" :title="t('gui.topbar.search_unavailable')">
        <NavGlyph name="search" class="gui-search-icon" />
        <Input
          type="search"
          class="gui-search-input"
          :placeholder="t('gui.topbar.search_placeholder')"
          :aria-label="t('gui.topbar.search_aria')"
          disabled
        />
        <span class="gui-kbd" aria-hidden="true">Ctrl + K</span>
      </div>
    </div>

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
      <!-- F90-40 / 0072-T: this is the same account menu as the Designer Header's shared core/auth
           AccountMenu (내 프로필 · 비밀번호 변경 · 로그아웃, same keys and look), kept inline here because
           the main screen's log out is two clicks with no confirmation (AccountMenu confirms first). -->
      <div v-if="user" ref="accountRoot" class="gui-account">
        <button
          ref="accountTrigger"
          type="button"
          class="gui-user"
          :aria-label="t('gui.designer.top.header.user', { name: user.username })"
          aria-haspopup="menu"
          :aria-expanded="accountOpen ? 'true' : 'false'"
          :aria-controls="accountOpen ? 'topbar-account-menu' : undefined"
          data-test="topbar-user"
          @keydown.down.prevent="showAccount()"
          @click="toggleAccount()"
        >
          <span class="gui-avatar" aria-hidden="true">{{ initial }}</span>
          <span class="gui-user-meta">
            <span class="gui-user-name" :title="user.username">{{ user.username }}</span>
            <span class="gui-user-sub">{{ roleLabel }}</span>
          </span>
          <LineIcon name="chevron-down" class="gui-user-chevron" />
        </button>
        <!-- The same three items as the Designer header's account menu (0016-CH look): who is
             signed in on a card, then profile / password, and log out in red below a separator.
             Log out here goes straight to the existing logout() — two clicks from the avatar (0072-T). -->
        <div
          v-if="accountOpen"
          id="topbar-account-menu"
          ref="accountMenu"
          role="menu"
          class="gui-account-menu"
          @keydown="menuKey"
        >
          <div class="gui-account-heading">
            <span class="gui-account-avatar" aria-hidden="true">{{ initial }}</span>
            <span class="gui-account-who"><b>{{ user.username }}</b><small v-if="user.email">{{ user.email }}</small></span>
          </div>
          <template v-for="item in accountItems" :key="item.key">
            <div v-if="item.key === 'logout'" class="gui-account-sep" role="separator" />
            <button
              role="menuitem"
              type="button"
              :class="{ 'is-out': item.key === 'logout' }"
              :data-test="'topbar-account-' + item.key"
              :title="t('gui.accountMenu.' + item.key)"
              @click="accountAction(item.key)"
            >
              <LineIcon :name="item.icon" />{{ t('gui.accountMenu.' + item.key) }}
            </button>
          </template>
        </div>
      </div>
    </div>
  </header>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink, useRouter } from 'vue-router'
import { useCurrentUser } from '@/core/auth/currentUser'
import { logout } from '@/core/auth/logout'
// F90-40: not using the shared core/auth/AccountMenu.vue here — it asks window.confirm before logout(),
// which the main screen's menu deliberately does not (0072-T).
import { systemRole } from '@shared/permissions/capabilities'
import { PRODUCT_NAME } from '@shared/productName'
import IconButton from '@/components/ui/IconButton.vue'
import Input from '@/components/ui/Input.vue'
import LineIcon, { type LineIconName } from '@/components/ui/LineIcon.vue'
import NavGlyph from './NavGlyph.vue'

const { t } = useI18n()
const { user } = useCurrentUser()
const router = useRouter()
const initial = computed(() => user.value?.username.charAt(0).toUpperCase() ?? '')

const roleLabel = computed(() =>
  // A label for the role the server reported in /auth/me's capabilities — not a permission check.
  systemRole() === 'system_admin' ? t('gui.topbar.user_role_admin') : t('gui.topbar.user_role_member'),
)

// Account menu (0072-T): profile, password, log out — the Designer header's items and keys.
const accountOpen = ref(false)
const accountRoot = ref<HTMLElement | null>(null)
const accountTrigger = ref<HTMLButtonElement | null>(null)
const accountMenu = ref<HTMLElement | null>(null)
const accountItems = [
  { key: 'profile', icon: 'user' },
  { key: 'password', icon: 'lock' },
  { key: 'logout', icon: 'logout' },
] as const satisfies readonly { key: string; icon: LineIconName }[]
type AccountKey = (typeof accountItems)[number]['key']

function closeAccount(restoreFocus = false) {
  accountOpen.value = false
  if (restoreFocus) accountTrigger.value?.focus()
}
async function showAccount() {
  accountOpen.value = true
  await nextTick()
  accountMenu.value?.querySelector<HTMLButtonElement>('button')?.focus()
}
function toggleAccount() {
  if (accountOpen.value) closeAccount(true)
  else void showAccount()
}
async function accountAction(key: AccountKey) {
  closeAccount(true)
  // No confirmation step: the main screen's log out is two clicks, avatar → 로그아웃 (0072-T).
  if (key === 'logout') await logout()
  else await router.push({ name: key === 'profile' ? 'settings-me-account' : 'settings-me-security' })
}
function menuKey(event: KeyboardEvent) {
  if (event.key === 'Tab') { closeAccount(); return }
  const buttons = Array.from(accountMenu.value?.querySelectorAll<HTMLButtonElement>('button') ?? [])
  const index = buttons.indexOf(document.activeElement as HTMLButtonElement)
  let target: number
  if (event.key === 'ArrowDown') target = (index + 1) % buttons.length
  else if (event.key === 'ArrowUp') target = (index - 1 + buttons.length) % buttons.length
  else if (event.key === 'Home') target = 0
  else if (event.key === 'End') target = buttons.length - 1
  else return
  event.preventDefault()
  buttons[target]?.focus()
}
function outside(event: Event) {
  if (accountOpen.value && event.target instanceof Node && !accountRoot.value?.contains(event.target)) closeAccount()
}
function escape(event: KeyboardEvent) {
  if (accountOpen.value && event.key === 'Escape') { event.preventDefault(); closeAccount(true) }
}
onMounted(() => {
  document.addEventListener('pointerdown', outside)
  document.addEventListener('focusin', outside)
  document.addEventListener('keydown', escape)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', outside)
  document.removeEventListener('focusin', outside)
  document.removeEventListener('keydown', escape)
})
watch(() => user.value?.username, () => closeAccount())
</script>

<style scoped>
.gui-topbar {
  display: grid;
  grid-template-columns: var(--fg2-sidebar-w) minmax(0, 1fr) auto;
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

.gui-search-wrap {
  display: flex;
  justify-content: center;
  min-width: 0;
  padding: 0 22px;
}

.gui-search {
  width: min(660px, 100%);
  height: 42px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 14px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: 8px;
  background: linear-gradient(180deg, rgba(18, 31, 47, 0.92), rgba(12, 24, 38, 0.92));
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.02);
  color: var(--fg2-muted);
  cursor: not-allowed;
}

.gui-search-icon {
  flex: 0 0 17px;
  width: 17px;
  height: 17px;
  opacity: 0.78;
}

.gui-search-input {
  flex: 1;
  min-width: 0;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font-size: 13px;
  cursor: not-allowed;
}

.gui-search-input::placeholder {
  color: var(--fg2-muted);
  opacity: 1;
}

/* Input's own `.ui-input:disabled` rule dims opacity; this field was
   always disabled and never dimmed before the Primitive swap, so pin it back to HEAD's
   baseline. The combined selector guarantees it wins regardless of scoped-style
   injection order, unlike a same-specificity single-class override. */
.gui-search-input.ui-input:disabled {
  opacity: 1;
}

/* The mockup's `.search span { flex: 1 }` also matches its kbd span, so the shortcut
   box shares the bar's width with the placeholder — reproduced as drawn. */
.gui-kbd {
  flex: 1;
  min-width: 0;
  font-size: 13px;
  color: #c4d1e0;
  background: #0b1624;
  border: 1px solid var(--fg2-line);
  padding: 4px 7px;
  border-radius: 5px;
  white-space: nowrap;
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

/* Same raised card as the Designer header's account menu (0016-CH), on theme.css tokens. */
.gui-account-menu {
  position: absolute;
  right: 0;
  top: calc(100% + 10px);
  z-index: 100;
  width: 280px;
  max-width: calc(100vw - 24px);
  padding: 8px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-pop-radius);
  background: var(--fg2-pop-surface);
  color: var(--fg2-text);
  box-shadow: var(--fg2-pop-shadow);
  font-size: var(--fg2-fs-body);
}

.gui-account-heading {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
  margin-bottom: 8px;
  padding: 12px;
  border: 1px solid var(--fg2-line);
  border-radius: 12px;
  background: var(--fg2-inset-bg);
}

.gui-account-avatar {
  display: grid;
  flex: none;
  place-items: center;
  width: 40px;
  height: 40px;
  border-radius: 50%;
  background: #2563eb;
  color: #fff;
  font-size: 14px;
  font-weight: 700;
}

.gui-account-who {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  overflow-wrap: anywhere;
}

.gui-account-who b {
  font-size: 14px;
  font-weight: 700;
}

.gui-account-who small {
  color: var(--fg2-text-3);
  font-size: var(--fg2-fs-sub);
}

.gui-account-menu button {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  height: 40px;
  padding: 0 10px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: var(--fg2-text-2);
  font: inherit;
  font-size: var(--fg2-fs-body);
  font-weight: 550;
  text-align: left;
  cursor: pointer;
}

.gui-account-menu button:hover,
.gui-account-menu button:focus-visible {
  background: rgba(124, 192, 255, 0.08);
  color: var(--fg2-text);
}

.gui-account-menu button:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}

.gui-account-menu button :deep(svg) {
  width: 28px;
  height: 28px;
  padding: 6px;
  border-radius: 8px;
  background: rgba(124, 192, 255, 0.08);
  color: #9cc8f5;
}

.gui-account-menu button.is-out {
  color: #ff9aa8;
}

.gui-account-menu button.is-out :deep(svg) {
  background: rgba(255, 100, 120, 0.1);
  color: #ff9aa8;
}

.gui-account-sep {
  height: 1px;
  margin: 6px 4px;
  background: var(--fg2-line);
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

  .gui-search-wrap,
  .gui-user-meta {
    display: none;
  }

  .gui-user-area {
    padding-right: 16px;
  }
}
</style>
