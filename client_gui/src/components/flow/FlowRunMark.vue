<template>
  <!-- A Flow run's mark, shared by the Flow tab and the project tree. Running spins, stopping spins dimmed, paused shows two bars. -->
  <span class="flow-run-mark" :class="`is-${state}`" role="img" :aria-label="label" :title="tooltip ? label : undefined" />
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

/** the run states that have a mark (the run lock's statuses). */
export type FlowRunState = 'running' | 'paused' | 'stopping'

const props = withDefaults(defineProps<{ state: FlowRunState; tooltip?: boolean }>(), { tooltip: true })

const { t } = useI18n()
const label = computed(() => t(`gui.designer.center.tab_run.${props.state}`))
</script>

<style scoped>
.flow-run-mark {
  display: inline-block;
  box-sizing: border-box;
  width: 10px;
  height: 10px;
  vertical-align: -1px;
}

.flow-run-mark.is-running,
.flow-run-mark.is-stopping {
  border: 1.6px solid var(--fg2-theme-line-strong, rgba(139, 181, 239, 0.25));
  border-top-color: var(--fg2-blue, #8bb5ef);
  border-radius: 50%;
  animation: flow-run-mark-spin 0.8s linear infinite;
}

.flow-run-mark.is-stopping {
  border-top-color: var(--fg2-muted);
  opacity: 0.6;
  animation-duration: 1.6s;
}

.flow-run-mark.is-paused {
  width: 8px;
  border-left: 2.5px solid var(--fg2-status-warning-fg, #e3b341);
  border-right: 2.5px solid var(--fg2-status-warning-fg, #e3b341);
}

@keyframes flow-run-mark-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .flow-run-mark.is-running,
  .flow-run-mark.is-stopping {
    animation: none;
  }
}
</style>
