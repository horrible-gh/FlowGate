<!-- @third-party Phosphor: https://github.com/phosphor-icons/core; MIT. Full text: third_party/licenses/phosphor-LICENSE.txt at repository root. -->
<template>
  <IconButton class="cib" :class="{ 'cib--error': icon === 'error' }" variant="secondary" size="sm" :label="label" :title="label">
    <svg v-if="icon === 'document'" viewBox="0 0 16 16" aria-hidden="true">
      <path d="M4 1.75h5.1l3.15 3.15v9.35H4z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round" />
      <path d="M9 1.75V5h3.25M6.1 8.1h4.1M6.1 10.6h4.1" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" />
    </svg>
    <svg v-else-if="icon === 'download'" viewBox="0 0 256 256" fill="currentColor" aria-hidden="true"><path :d="DOWNLOAD_PATH" /></svg>
    <svg v-else viewBox="0 0 16 16" aria-hidden="true">
      <circle cx="8" cy="8" r="6.2" fill="none" stroke="currentColor" stroke-width="1.5" />
      <path d="M8 4.6v4.2" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
      <circle cx="8" cy="11.3" r=".95" fill="currentColor" />
    </svg>
  </IconButton>
</template>

<script setup lang="ts">
// The icon buttons of the command and file request lines and windows: the document opens, the exclamation mark opens at the
// error, the arrow downloads.
import IconButton from '../../components/ui/IconButton.vue'

/** Phosphor Icons `download-simple` (regular, 256 viewBox; MIT), as in the document window. */
const DOWNLOAD_PATH =
  'M224,144v64a8,8,0,0,1-8,8H40a8,8,0,0,1-8-8V144a8,8,0,0,1,16,0v56H208V144a8,8,0,0,1,16,0Zm-101.66,5.66a8,8,0,0,0,11.32,0l40-40a8,8,0,0,0-11.32-11.32L136,124.69V32a8,8,0,0,0-16,0v92.69L93.66,98.34a8,8,0,0,0-11.32,11.32Z'

defineProps<{ icon: 'document' | 'download' | 'error'; label: string }>()
</script>

<style scoped>
.cib--error,
.cib--error:hover:not(:disabled) {
  border-color: var(--fg2-status-danger-border);
  color: var(--fg2-status-danger-fg);
}

html[data-device]:not([data-device='desktop']) .cib {
  position: relative;
}

html[data-device]:not([data-device='desktop']) .cib::after {
  content: '';
  position: absolute;
  inset: -9px; /* 1px border: 44×44 */
}
</style>
