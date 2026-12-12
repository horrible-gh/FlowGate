<template>
  <!-- the investigation card's ⋯ menu items: the common run-card items
       (Run history · ■ Abort · ↻ Rerun), all shown disabled until their API exists (D#1 §8.4). -->
  <InspectorRunMenu data-test="inspector-research-menu" />
</template>

<script setup lang="ts">
import type { InspectorTarget } from '../../inspectorTarget'
import InspectorRunMenu from '../../parts/InspectorRunMenu.vue'

defineProps<{
  target: InspectorTarget
  close?: () => void
}>()
</script>
