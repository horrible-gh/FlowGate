<template>
  <!-- Inspector status chip (parts): one short state label with a
       tone. The feature maps its own value to the label and tone; this part only shows them.
       Seven tones (including `running` in purple and `hold` in steel), an optional leading ● dot, an optional
       sub text after the label ("· Automatic", "2/4") and a hover title (the reason behind the state). -->
  <span
    class="inspector-status-chip"
    :class="[`inspector-status-chip--${tone}`, { 'inspector-status-chip--dot': dot }]"
    :title="title"
    data-test="inspector-status-chip"
    :data-tone="tone"
  >{{ label }}<span v-if="sub" class="inspector-status-chip-sub" data-test="inspector-status-chip-sub">· {{ sub }}</span></span>
</template>

<script setup lang="ts">
export type InspectorChipTone = 'neutral' | 'info' | 'success' | 'warning' | 'danger' | 'running' | 'hold'

withDefaults(
  defineProps<{
    label: string
    tone?: InspectorChipTone
    /** Short text after the label ("자동", "2/4"); shown as `· sub`. */
    sub?: string | null
    /** Leading ● dot (the header state pill). */
    dot?: boolean
    /** Hover text: the reason behind the state (a rejection reason, "Automatic approval — Run All"). */
    title?: string
  }>(),
  { tone: 'neutral', sub: null, dot: false, title: undefined },
)
</script>

<style scoped>
.inspector-status-chip {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 5px;
  max-width: 100%;
  height: 20px;
  padding: 0 8px;
  overflow: hidden;
  border: 1px solid var(--fg2-theme-line-strong, #2c4560);
  border-radius: var(--fg2-control-radius-pill);
  background: var(--fg2-theme-panel, #14243a);
  color: var(--fg2-theme-muted, #8ea4bb);
  font-size: 11px;
  font-weight: 700;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.inspector-status-chip--dot::before {
  content: '';
  flex: 0 0 auto;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}

.inspector-status-chip-sub {
  font-weight: 500;
  opacity: 0.85;
}

.inspector-status-chip--info {
  border-color: var(--fg2-theme-info-line, #2d5f9b);
  background: var(--fg2-theme-info-bg, #10294a);
  color: var(--fg2-accent, #8cc0ff);
}

.inspector-status-chip--running {
  border-color: var(--fg2-theme-violet-line, #5e4b9e);
  background: var(--fg2-theme-violet-bg, #201a3c);
  color: var(--fg2-theme-violet, #c9b6ff);
}

.inspector-status-chip--warning {
  border-color: var(--fg2-theme-warn-line, #7b5a17);
  background: var(--fg2-theme-warn-bg, #3b2a0d);
  color: var(--fg2-theme-warn, #ffc75d);
}

.inspector-status-chip--danger {
  border-color: var(--fg2-theme-danger-line, #71313d);
  background: var(--fg2-theme-danger-bg, #3a1c24);
  color: var(--fg2-theme-danger, #ff9eae);
}

.inspector-status-chip--success {
  border-color: var(--fg2-theme-ok-line, #246c53);
  background: var(--fg2-theme-ok-bg, #0d2b22);
  color: var(--fg2-theme-ok, #72e4b8);
}

.inspector-status-chip--hold {
  border-color: var(--fg2-theme-line-strong, #315271);
  background: var(--fg2-theme-panel, #172b42);
  color: var(--fg2-accent, #9fc4e8);
}
</style>
