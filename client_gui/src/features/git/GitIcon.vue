<template>
  <svg
    class="gx-icon"
    viewBox="0 0 24 24"
    :width="size"
    :height="size"
    fill="none"
    stroke="currentColor"
    stroke-width="2"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    focusable="false"
    :data-icon="name"
  ><path :d="GIT_ICON_PATHS[name]" /></svg>
</template>

<script lang="ts">
// the line icons of the approved Git tab mockup (v16, 9cn8mjxm), path for
// path, so the tab draws the same shapes as the mockup instead of letter glyphs (⑂ ◫ ☷ ⟳).
export const GIT_ICON_PATHS = {
  commit: 'M12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6z M3 12h6 M15 12h6',
  fetch: 'M12 4v12 M7 11l5 5l5-5 M5 20h14',
  merge: 'M6 3a3 3 0 1 0 0 6a3 3 0 0 0 0-6z M18 15a3 3 0 1 0 0 6a3 3 0 0 0 0-6z M6 9v12 M6 9a9 9 0 0 0 9 9',
  push: 'M12 20V8 M7 13l5-5l5 5 M5 4h14',
  refresh: 'M20 11a8 8 0 1 0-2.3 5.7 M20 4v7h-7',
  git: 'M6 3v12 M18 9a3 3 0 1 0 0-6a3 3 0 0 0 0 6z M6 21a3 3 0 1 0 0-6a3 3 0 0 0 0 6z M18 9a9 9 0 0 1-9 9',
  diff: 'M12 3v18 M5 8h4 M7 6v4 M15 16h4',
  next: 'M9 6l6 6l-6 6',
  back: 'M15 5l-7 7 7 7',
  down: 'M6 9l6 6l6-6',
  ok: 'M5 12l5 5L20 7',
  x: 'M6 6l12 12M18 6L6 18',
  spin: 'M12 3a9 9 0 1 0 9 9',
  // The Git station: a Flow's states, the window's full screen button and the narrow window's right column.
  conflict: 'M12 4L2.8 19.5h18.4z M12 10v4.5 M12 17h.01',
  failed: 'M3.5 12a8.5 8.5 0 1 0 17 0a8.5 8.5 0 1 0-17 0 M9 9l6 6 M15 9l-6 6',
  merging: 'M6 3v4c0 4 6 5 6 9v5 M18 3v4c0 4-6 5-6 9 M9 18l3 3l3-3',
  waiting: 'M3.5 12a8.5 8.5 0 1 0 17 0a8.5 8.5 0 1 0-17 0 M12 7.5V12l3 2',
  working: 'M3.5 12a8.5 8.5 0 1 0 17 0a8.5 8.5 0 1 0-17 0 M8.3 12h.01 M12 12h.01 M15.7 12h.01',
  merged: 'M3.5 12a8.5 8.5 0 1 0 17 0a8.5 8.5 0 1 0-17 0 M8.3 12.3l2.6 2.6l4.8-5.2',
  grow: 'M14 4h6v6 M20 4l-7 7 M10 20H4v-6 M4 20l7-7',
  shrink: 'M20 10h-6V4 M14 10l7-7 M4 14h6v6 M10 14l-7 7',
  detail: 'M4 5h16v14H4z M14 5v14',
  file: 'M6 3h8l4 4v14H6z M14 3v4h4 M9 12h6 M9 16h6',
  // A screen over a bar with a tab on it: the station goes on in a tab.
  tab: 'M4 4h16v16H4z M4 15h16 M11 15v5',
  // The station's branch groups and actions.
  star: 'M12 4l2.4 5 5.6.7-4.1 3.8 1.1 5.5-5-2.8-5 2.8 1.1-5.5L4 9.7 9.6 9z',
  cloud: 'M7 18a4 4 0 0 1-.5-8 5.5 5.5 0 0 1 10.6 1A3.6 3.6 0 0 1 17 18z',
  flow: 'M4 5h16 M4 12h16 M4 19h16 M8 3v4 M15 10v4 M11 17v4',
  add: 'M12 5v14 M5 12h14',
  trash: 'M5 7h14 M9 7V4h6v3 M7 7l1 13h8l1-13',
  more: 'M5 12h.01 M12 12h.01 M19 12h.01',
  undo: 'M9 14L4 9l5-5 M4 9h10a5.5 5.5 0 0 1 0 11h-3',
  copy: 'M9 9h11v11H9z M5 15H4V4h11v1',
  designer: 'M3 4.5h8v6H3z M13 13.5h8v6h-8z M7 10.5v6h6',
  swap: 'M8 4v15 M4.5 15.5L8 19l3.5-3.5 M16 20V5 M12.5 8.5L16 5l3.5 3.5',
} as const

export type GitIconName = keyof typeof GIT_ICON_PATHS
</script>

<script setup lang="ts">
withDefaults(defineProps<{ name: GitIconName; size?: number }>(), { size: 15 })
</script>

<style scoped>
.gx-icon { display:inline-block; flex:none; vertical-align:middle }
</style>
