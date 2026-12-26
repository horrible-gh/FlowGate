<template>
  <MoreScreen fill :title="title" :back-label="t(parent === null ? 'back' : 'up')" data-test="mobile-more-settings" :data-screen="String(route.name ?? '')" @back="back">
    <div class="fgs-phone"><RouterView /></div>
  </MoreScreen>
</template>

<script setup lang="ts">
// More › Settings: the frame of every settings screen on the phone — its title and a way back that goes up one level at
// a time (screen › scope › settings › More) — over the settings screens themselves, opened by a router of their own
// (phoneSettingsRouter.ts). A screen with unsaved edits asks its own question when it is left, as on the PC.
import { computed, provide, shallowReactive, watch } from 'vue'
import {
  routeLocationKey, routerKey, RouterView, routerViewLocationKey, START_LOCATION, viewDepthKey, type RouteLocationNormalizedLoaded,
} from 'vue-router'
import { useI18n } from 'vue-i18n'
import { providePhoneFrame } from '@/features/settings/components/phoneFrame'
import { SETTINGS_PAGES, useSettingsMenu } from '@/features/settings/settingsMenu'
import '@/features/settings/settings.css'
import { useMobileMessages } from '../../../mobileMessages'
import MoreScreen from '../MoreScreen.vue'
import { createPhoneSettingsRouter, PHONE_CARDS_ROUTE, PHONE_HUB_PATH, PHONE_PREFERENCES_ROUTE, PHONE_SCOPE_ROUTE, phoneScopePath } from './phoneSettingsRouter'
import './phoneSettings.css'

const emit = defineEmits<{ back: []; project: []; tools: [] }>()

const t = useMobileMessages('more_settings', {
  ko: { title: '설정', back: '더보기로', up: '뒤로' },
  en: { title: 'Settings', back: 'Back to More', up: 'Back' },
  ja: { title: '設定', back: 'その他へ', up: '戻る' },
})
// The names of the screens are the PC settings' own.
const { t: tg } = useI18n()
const menu = useSettingsMenu()

const router = createPhoneSettingsRouter(() => emit('project'))
const route = router.currentRoute

// What `useRoute()`, `useRouter()`, `RouterLink` and `RouterView` read inside (as app/workspace/WorkspacePane.vue does for a tab).
const current = {} as RouteLocationNormalizedLoaded
for (const field of Object.keys(START_LOCATION) as (keyof RouteLocationNormalizedLoaded)[]) {
  Object.defineProperty(current, field, { get: () => route.value[field], enumerable: true })
}
provide(routerKey, router)
provide(routeLocationKey, shallowReactive(current))
provide(routerViewLocationKey, route)
provide(viewDepthKey, 0)
const frame = providePhoneFrame()

const page = computed(() => SETTINGS_PAGES.find((item) => item.routeName === route.value.name) ?? null)

const title = computed(() => {
  if (frame.detail.value) return frame.detail.value.title()
  switch (route.value.name) {
    case PHONE_SCOPE_ROUTE: return tg(`gui.settings.scope.${String(route.value.params.scope)}`)
    case PHONE_CARDS_ROUTE: return tg('gui.taskbar.group_cards')
    case PHONE_PREFERENCES_ROUTE: return tg('gui.settings.preferences.title')
    case 'settings-workspace-detail': return tg('gui.settings.manage_nav.workspace_settings')
    default: return page.value ? tg(page.value.labelKey) : t('title')
  }
})

/** The level above, or null on the first settings screen (above it is More). */
const parent = computed<string | null>(() => {
  switch (route.value.name) {
    case undefined:
    case null:
    case 'settings': return null
    case PHONE_SCOPE_ROUTE: return PHONE_HUB_PATH
    case PHONE_CARDS_ROUTE:
    case PHONE_PREFERENCES_ROUTE: return phoneScopePath('me')
    // With one workspace its settings are the menu's entry itself, no list in between (settingsMenu.ts).
    case 'settings-workspace-detail': {
      const list = SETTINGS_PAGES.find((item) => item.key === 'workspace')!.path
      return menu.value.some((item) => item.path === list) ? list : phoneScopePath('manage')
    }
    default: return page.value ? phoneScopePath(page.value.scope) : PHONE_HUB_PATH
  }
})

function back(): void {
  if (frame.detail.value) frame.detail.value.close()
  else if (parent.value === null) emit('back')
  else void router.push(parent.value)
}

// The login windows of the tools live outside this screen, so a login goes on when it is left (as on the PC).
watch(() => route.value.name, (name) => {
  if (name === 'settings-system-tools') emit('tools')
})

void router.push(PHONE_HUB_PATH)
</script>
