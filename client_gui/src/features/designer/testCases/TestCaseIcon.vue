<template><svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><path :d="PATHS[name]" /></svg></template>
<script setup lang="ts">
const PATHS = {
  cards: 'M9 3h6 M10 3v6l-5 9.5a1.7 1.7 0 0 0 1.5 2.5h11a1.7 1.7 0 0 0 1.5-2.5L14 9V3 M8 15h8',
  group: 'M3 6.5a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1V18a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z',
  edit: 'M14 6l4 4l-8 8H6v-4l8-8z M12 8l4 4',
  save: 'M5 12.5l4.5 4.5L19 7.5',
  delete: 'M4 7h16 M9 7V4h6v3 M6.5 7l1 13h9l1-13 M10 11v5 M14 11v5',
} as const
defineProps<{ name: keyof typeof PATHS }>()
</script>
<style scoped>
svg { display: block; flex: none; fill: none; stroke: currentColor; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }
</style>
