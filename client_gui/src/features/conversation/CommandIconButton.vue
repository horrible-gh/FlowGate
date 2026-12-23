<template>
  <IconButton class="cib" :class="{ 'cib--error': icon === 'error' }" variant="secondary" size="sm" :label="label" :title="label">
    <svg v-if="icon === 'document'" viewBox="0 0 16 16" aria-hidden="true">
      <path d="M4 1.75h5.1l3.15 3.15v9.35H4z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round" />
      <path d="M9 1.75V5h3.25M6.1 8.1h4.1M6.1 10.6h4.1" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" />
    </svg>
    <svg v-else viewBox="0 0 16 16" aria-hidden="true">
      <circle cx="8" cy="8" r="6.2" fill="none" stroke="currentColor" stroke-width="1.5" />
      <path d="M8 4.6v4.2" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
      <circle cx="8" cy="11.3" r=".95" fill="currentColor" />
    </svg>
  </IconButton>
</template>

<script setup lang="ts">
// The two icon buttons of the command line and list: the document opens, the exclamation mark opens at the error.
import IconButton from '../../components/ui/IconButton.vue'

defineProps<{ icon: 'document' | 'error'; label: string }>()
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
