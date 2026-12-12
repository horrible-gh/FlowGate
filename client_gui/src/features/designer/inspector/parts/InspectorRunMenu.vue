<template>
  <!-- the ⋯ menu items of a run card (insp.js menu-pop, n.mode === 'run'):
       Run history · ■ Abort · ↻ Rerun. The run history, the stop and the re-run of a card have no
       Inspector API yet (0048 D#1 §8.4: Graph Execution integration), so every item is shown disabled with that
       reason (0051-R §2.3) — the v7 menu keeps its shape, nothing looks as if it worked. Display
       only: a research / task card feature places it through its own wrapper.
       run control lives in the top Menu Bar / Toolbar (user decision,
       0052-CH seq 15 ③-3): ■ Abort and ↻ Rerun are the Run menu's Stop run / Rerun, so the card no
       longer repeats them. Run history has no top counterpart and stays. -->
  <div class="inspector-run-menu" data-test="inspector-run-menu">
    <InspectorMenuItem v-for="item in ITEMS" :key="item" :item="item" disabled :reason="t('gui.designer.inspector.unconnected')">{{ t(`gui.designer.inspector.menu.${item}`) }}</InspectorMenuItem>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import InspectorMenuItem from './InspectorMenuItem.vue'

const ITEMS = ['history'] as const

const { t } = useI18n()
</script>

<style scoped>
.inspector-run-menu {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
</style>
