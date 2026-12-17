<template>
  <PreferencesWindow />
  <CardManageWindow :flow-id="cardManageWindowUi.flowId" />
  <MeThemeWindow :ref="(el) => setWindowRef('theme', el)" :open="meWindowsUi.theme.open" v-model:minimized="meWindowsUi.theme.minimized" @close="closeMeWindow('theme')" />
  <MeAgentsWindow :ref="(el) => setWindowRef('agents', el)" :open="meWindowsUi.agents.open" v-model:minimized="meWindowsUi.agents.minimized" @close="closeMeWindow('agents')" />
  <MeAccountWindow :ref="(el) => setWindowRef('account', el)" :open="meWindowsUi.account.open" v-model:minimized="meWindowsUi.account.minimized" @close="closeMeWindow('account')" />
  <MeSecurityWindow :ref="(el) => setWindowRef('security', el)" :open="meWindowsUi.security.open" v-model:minimized="meWindowsUi.security.minimized" @close="closeMeWindow('security')" />
</template>

<script setup lang="ts">
import { onBeforeUnmount, watch } from 'vue'
import { ME_WINDOW_KEYS, cardManageWindowUi, closeMeWindow, closeSettingsWindows, meWindowsUi, type MeWindowKey } from '@/core/overlay/settingsWindows'
import CardManageWindow from './cardManage/CardManageWindow.vue'
import PreferencesWindow from './preferences/PreferencesWindow.vue'
import MeAccountWindow from './windows/MeAccountWindow.vue'
import MeAgentsWindow from './windows/MeAgentsWindow.vue'
import MeSecurityWindow from './windows/MeSecurityWindow.vue'
import MeThemeWindow from './windows/MeThemeWindow.vue'

const windowRefs: Partial<Record<MeWindowKey, { bringToFront?: () => void } | null>> = {}
function setWindowRef(key: MeWindowKey, el: unknown) { windowRefs[key] = el as { bringToFront?: () => void } | null }
for (const key of ME_WINDOW_KEYS) watch(() => meWindowsUi[key].raise, () => windowRefs[key]?.bringToFront?.())
onBeforeUnmount(closeSettingsWindows)
</script>
