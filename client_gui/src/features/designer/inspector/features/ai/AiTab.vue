<template>
  <!-- the AI tab is the card's AI settings only — instruction · Run · review AI,
       Review count and Advanced ▾. The invocation history is no longer drawn here; its server record and read API stay. -->
  <div data-test="inspector-ai">
    <SettingsTab :target="target" panel="ai" />
  </div>
</template>
<script setup lang="ts">
import type { InspectorTarget } from '../../inspectorTarget'
import SettingsTab from '../settings/SettingsTab.vue'
defineProps<{ target: InspectorTarget }>()
</script>
