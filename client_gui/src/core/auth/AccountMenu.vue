<template>
  <!-- The signed-in person's account menu, shared by the main screen Topbar and the Designer
       Header (flowgate.v02test.0090 F90-40). The items, their destinations, the keyboard
       handling, outside/focus dismissal and the 0016-CH card look are the ones the Designer
       Header had. Each screen draws its own trigger through the `trigger` slot, so the
       trigger keeps that screen's scoped styles; the slot hands over the aria attributes and
       the open actions. -->
  <div v-if="user" ref="root" class="account-menu-root">
    <slot name="trigger" :attrs="triggerAttrs" :toggle="toggle" :openFromKey="openFromKey" :initial="initial" :user="user" />
    <!-- 0016-CH (mockup basodrr4 option B): who is signed in on a card at the top, then the
         items with tinted line icons; 로그아웃 sits apart below a separator in red. -->
    <div v-if="open" :id="menuId" ref="menu" role="menu" class="account-menu" @keydown="menuKey">
      <div class="account-menu-heading">
        <span class="account-menu-avatar" aria-hidden="true">{{ initial }}</span>
        <span class="account-menu-who"><b>{{ user.username }}</b><small v-if="user.email">{{ user.email }}</small></span>
      </div>
      <template v-for="item in ACCOUNT_ITEMS" :key="item.key">
        <div v-if="item.key === 'logout'" class="account-menu-sep" role="separator" />
        <button role="menuitem" type="button" :class="{ 'is-out': item.key === 'logout' }" :data-test="'account-' + item.key" :title="t('gui.accountMenu.' + item.key)" @click="action(item.key)">
          <LineIcon :name="item.icon" />{{ t('gui.accountMenu.' + item.key) }}
        </button>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { routerKey } from 'vue-router'
import { useI18n } from 'vue-i18n'
import LineIcon, { type LineIconName } from '@/components/ui/LineIcon.vue'
import { useCurrentUser, type CurrentUser } from './currentUser'
import { logout } from './logout'

const props = defineProps<{ menuId: string }>()

interface AccountTriggerAttrs {
  'aria-haspopup': 'menu'
  'aria-expanded': boolean
  'aria-controls': string | undefined
  'data-account-trigger': ''
}

defineSlots<{
  trigger(props: { attrs: AccountTriggerAttrs; toggle: () => void; openFromKey: () => void; initial: string; user: Pick<CurrentUser, 'username' | 'email'> }): unknown
}>()

const ACCOUNT_ITEMS = [
  { key: 'profile', icon: 'user' },
  { key: 'password', icon: 'lock' },
  { key: 'logout', icon: 'logout' },
] as const satisfies readonly { key: string; icon: LineIconName }[]
type AccountItemKey = typeof ACCOUNT_ITEMS[number]['key']

const { t } = useI18n()
const { user } = useCurrentUser()
// Routing stays here, at the menu; callers do not need a router of their own.
const router = inject(routerKey, null)

const open = ref(false)
const root = ref<HTMLElement | null>(null)
const menu = ref<HTMLElement | null>(null)

const initial = computed(() => user.value?.username.charAt(0).toUpperCase() ?? '')
const triggerAttrs = computed<AccountTriggerAttrs>(() => ({
  'aria-haspopup': 'menu',
  'aria-expanded': open.value,
  'aria-controls': open.value ? props.menuId : undefined,
  'data-account-trigger': '',
}))

function trigger(): HTMLElement | null {
  return root.value?.querySelector<HTMLElement>('[data-account-trigger]') ?? null
}
function close(restoreFocus = false) {
  open.value = false
  if (restoreFocus) trigger()?.focus()
}
async function openFromKey() {
  open.value = true
  await nextTick()
  menu.value?.querySelector<HTMLButtonElement>('button')?.focus()
}
function toggle() {
  if (open.value) close(true)
  else void openFromKey()
}
async function action(key: AccountItemKey) {
  close(true)
  if (key === 'logout') {
    if (window.confirm(t('gui.accountMenu.confirmLogout'))) await logout()
  } else {
    await router?.push({ name: key === 'profile' ? 'settings-me-account' : 'settings-me-security' })
  }
}
function menuKey(event: KeyboardEvent) {
  if (event.key === 'Tab') { close(); return }
  const buttons = Array.from(menu.value?.querySelectorAll<HTMLButtonElement>('button') ?? [])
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
function outside(event: PointerEvent) {
  if (event.target instanceof Node && !root.value?.contains(event.target)) close()
}
function escape(event: KeyboardEvent) {
  if (open.value && event.key === 'Escape') { event.preventDefault(); close(true) }
}
function focusOutside(event: FocusEvent) {
  if (event.target instanceof Node && !root.value?.contains(event.target)) close()
}
onMounted(() => {
  document.addEventListener('pointerdown', outside)
  document.addEventListener('keydown', escape)
  document.addEventListener('focusin', focusOutside)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', outside)
  document.removeEventListener('keydown', escape)
  document.removeEventListener('focusin', focusOutside)
})
watch(() => user.value?.username, () => close())

defineExpose({ close })
</script>

<style scoped>
.account-menu-root { position: relative; }
/* 0016-CH (mockup basodrr4 option B): the raised card menu, on theme.css's type scale. */
.account-menu { position: absolute; right: 0; top: calc(100% + 10px); z-index: 100; width: 280px; max-width: calc(100vw - 24px); padding: 8px; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-pop-radius); background: var(--fg2-pop-surface); color: var(--fg2-text); box-shadow: var(--fg2-pop-shadow); font-size: var(--fg2-fs-body); }
.account-menu-heading { display: flex; align-items: center; gap: 12px; min-width: 0; margin-bottom: 8px; padding: 12px; border: 1px solid var(--fg2-line); border-radius: 12px; background: var(--fg2-inset-bg); }
.account-menu-avatar { display: grid; flex: none; place-items: center; width: 40px; height: 40px; border-radius: 50%; background: #2563eb; color: #fff; font-size: 14px; font-weight: 700; }
.account-menu-who { display: flex; flex-direction: column; gap: 2px; min-width: 0; overflow-wrap: anywhere; }
.account-menu-who b { font-size: 14px; font-weight: 700; }
.account-menu-who small { color: var(--fg2-text-3); font-size: var(--fg2-fs-sub); }
.account-menu button { display: flex; align-items: center; gap: 12px; width: 100%; height: 40px; padding: 0 10px; border: 0; border-radius: 9px; background: transparent; color: var(--fg2-text-2); font: inherit; font-size: var(--fg2-fs-body); font-weight: 550; text-align: left; cursor: pointer; }
.account-menu button:hover, .account-menu button:focus-visible { background: rgba(124, 192, 255, 0.08); color: var(--fg2-text); }
.account-menu button:focus-visible { outline: 2px solid var(--fg2-focus); outline-offset: -2px; }
.account-menu button :deep(svg) { width: 28px; height: 28px; padding: 6px; border-radius: 8px; background: rgba(124, 192, 255, 0.08); color: #9cc8f5; }
.account-menu button.is-out { color: #ff9aa8; }
.account-menu button.is-out :deep(svg) { background: rgba(255, 100, 120, 0.1); color: #ff9aa8; }
.account-menu-sep { height: 1px; margin: 6px 4px; background: var(--fg2-line); }
</style>
