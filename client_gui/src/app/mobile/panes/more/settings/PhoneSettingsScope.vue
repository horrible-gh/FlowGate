<template>
  <div class="pscope" :data-scope="scope" data-test="phone-settings-scope">
    <section v-for="group in groups" :key="group.key" class="pscope-group">
      <h2 v-if="group.key">{{ t(group.key) }}</h2>
      <MoreRows :rows="group.rows" @select="open" />
    </section>
  </div>
</template>

<script setup lang="ts">
// The screens of one settings scope, as the PC's settings menu offers them to this person (settingsMenu.ts): a screen
// without permission is not listed. My settings also lists 「내 카드 관리」 and 「환경설정」.
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useSettingsMenu } from '@/features/settings/settingsMenu'
import MoreRows, { type MoreRow } from '../MoreRows.vue'
import { PHONE_CARDS_PATH, PHONE_PREFERENCES_PATH } from './phoneSettingsRouter'

const props = defineProps<{ scope: string }>()

const { t } = useI18n()
const router = useRouter()
const menu = useSettingsMenu()

const OWN_SCREENS: Readonly<Record<string, { path: string; labelKey: string }>> = {
  cards: { path: PHONE_CARDS_PATH, labelKey: 'gui.taskbar.group_cards' },
  preferences: { path: PHONE_PREFERENCES_PATH, labelKey: 'gui.settings.preferences.title' },
}

const pages = computed(() => menu.value.filter((page) => page.scope === props.scope))

/** One block per heading of the PC menu (System has two); the other scopes are one block without a heading. */
const groups = computed(() => {
  const blocks: { key: string; rows: MoreRow[] }[] = []
  for (const page of pages.value) {
    const key = page.groupKey ?? ''
    let block = blocks.find((item) => item.key === key)
    if (!block) blocks.push(block = { key, rows: [] })
    block.rows.push({ key: page.key, label: t(page.labelKey) })
  }
  if (props.scope === 'me') {
    const own = Object.entries(OWN_SCREENS).map(([key, screen]) => ({ key, label: t(screen.labelKey) }))
    if (blocks.length) blocks[0].rows.push(...own)
    else blocks.push({ key: '', rows: own })
  }
  return blocks
})

function open(key: string): void {
  const path = pages.value.find((page) => page.key === key)?.path ?? OWN_SCREENS[key]?.path
  if (path) void router.push(path)
}
</script>

<style scoped>
.pscope {
  height: 100%;
  box-sizing: border-box;
  overflow: auto;
  padding: 12px;
  color: var(--fg2-text);
  font-size: var(--fg2-fs-body);
}

.pscope-group + .pscope-group {
  margin-top: 18px;
}

.pscope-group h2 {
  margin: 0 0 8px;
  font-size: var(--fg2-fs-body);
  font-weight: 700;
}
</style>
