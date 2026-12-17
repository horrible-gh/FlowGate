<template>
  <SettingsShell scope="me">
    <template #nav><SettingsSubnav :items="meNav" active="card_run" /></template>
    <!-- the four times of the taskbar's 「내 카드 관리」 window (its 「작업」·「테스트」 tabs). -->
    <section class="fgs-panel" data-panel="me-card-run">
      <div class="fgs-phead"><span class="fgs-tico"><SettingsIcon name="timer" size="lg" /></span><div class="fgs-ptitle"><h2>{{ t('gui.settings.me_nav.card_run') }}</h2></div></div>
      <div class="fgs-panel-body"><CardRunPanel /></div>
    </section>
  </SettingsShell>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import SettingsIcon from '../SettingsIcon.vue'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import { useMeNav } from '../components/meNav'
import CardRunPanel from '../cardManage/CardRunPanel.vue'

const { t } = useI18n()
const meNav = useMeNav()
</script>
