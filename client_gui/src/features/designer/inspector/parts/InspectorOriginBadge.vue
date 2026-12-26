<template>
  <!-- the v7 origin badge (insp-v7 `.org-badge`): who put the Node on the
       Canvas — 🤖 AI (AI delegation expanded it) or ⇉ WP (a human work plan expanded it). A Node a
       person placed from the Palette has none. Shown in the header and on the settings origin line;
       `label` replaces the default text (the WP card's "Author / AI"). -->
  <span
    class="inspector-origin-badge"
    :class="`inspector-origin-badge--${origin}`"
    :title="title ?? t(`gui.designer.inspector.origin.${origin}_title`)"
    data-test="inspector-origin-badge"
    :data-origin="origin"
  >{{ label ?? t(`gui.designer.inspector.origin.${origin}`) }}</span>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'

withDefaults(
  defineProps<{
    origin: 'ai' | 'wp'
    label?: string | null
    title?: string | null
  }>(),
  { label: null, title: null },
)

const { t } = useI18n()
</script>

<style scoped>
.inspector-origin-badge {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  height: 20px;
  padding: 0 7px;
  border: 1px solid var(--fg2-theme-violet-line, #5e4b9e);
  border-radius: var(--fg2-theme-r, 6px);
  background: var(--fg2-theme-violet-bg, #201a3c);
  color: var(--fg2-theme-violet, #d3c4ff);
  font-size: var(--fg2-theme-fs-xs, 10.5px);
  font-weight: 750;
  white-space: nowrap;
}

.inspector-origin-badge--wp {
  border-color: var(--fg2-theme-ok-line, #1f6b74);
  background: var(--fg2-theme-ok-bg, #0c2a33);
  color: var(--fg2-theme-ok, #7fe3ec);
}
</style>
