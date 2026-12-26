<template>
  <div class="settings-shell-view" :class="{ 'is-phone': phone }">
    <div :class="phone ? undefined : 'fgs-layout'">
      <!-- The phone has no list on the left: only the page's own tabs of the `nav` slot are left (SettingsSubnav). -->
      <slot v-if="phone" name="nav" />
      <SettingsNav v-else :current="scope">
        <slot name="nav" />
      </SettingsNav>
      <main class="fgs-content">
        <SystemRestartBanner v-if="scope === 'system'" />
        <slot />
      </main>
    </div>
  </div>
</template>

<script setup lang="ts">
// The frame every Environment Settings screen renders in (mockup ⑩): the
// settings navigation on the left — Preferences overview, the scopes of the shared settings menu
// (../settingsMenu) and, under the scope shown, the page's own sub-navigation from the `nav` slot
// — and the screen's content card on the right. The breadcrumb and the scope tab row of 0076 are
// gone: the navigation already says where the screen is. Loading the page's data stays with the
// page itself. Every System screen starts with the "N waiting for restart · Restart server" strip
// (SystemRestartBanner), shown only while a start-time value waits for a restart.
import SettingsNav from './SettingsNav.vue'
import SystemRestartBanner from './SystemRestartBanner.vue'
import { usePhoneFrame } from './phoneFrame'
import type { SettingsScopeKey } from '../settingsMenu'
import '../settings.css'

/** 'workspace' is only passed by the Workspace views, which no route opens any more. */
export type SettingsScope = SettingsScopeKey | 'workspace'

defineProps<{ scope: SettingsScope }>()

const phone = usePhoneFrame() !== null
</script>

<style scoped>
.settings-shell-view {
  height: 100%;
  min-height: 0;
  overflow-y: auto;
  padding: 22px 28px 48px;
}

.fgs-content {
  min-width: 0;
}

@media (max-width: 1080px) {
  .settings-shell-view {
    padding: 18px 18px 40px;
  }
}

.settings-shell-view.is-phone {
  box-sizing: border-box;
  padding: 12px;
}
</style>
