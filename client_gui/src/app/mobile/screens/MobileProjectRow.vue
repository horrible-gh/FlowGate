<template>
  <li class="mprow-item">
    <button
      type="button"
      class="mprow"
      :class="{ 'is-current': current, 'is-new': highlighted }"
      :aria-current="current ? 'true' : undefined"
      :data-project-id="project.id"
      data-test="mobile-project-row"
      @click="emit('open', project)"
    >
      <span class="mprow-dot" :style="{ background: project.color ?? FALLBACK_COLOR }" aria-hidden="true"></span>
      <span class="mprow-info">
        <span class="mprow-name">{{ project.name }}</span>
        <span v-if="project.description" class="mprow-desc">{{ project.description }}</span>
      </span>
      <span class="mprow-chev" aria-hidden="true">›</span>
    </button>
  </li>
</template>

<script setup lang="ts">
import type { Project } from '@/features/project'

defineProps<{ project: Project; current?: boolean; highlighted?: boolean }>()
const emit = defineEmits<{ open: [project: Project] }>()

const FALLBACK_COLOR = '#64748b'
</script>

<style scoped>
.mprow-item {
  border-bottom: 1px solid var(--fg2-line);
}

.mprow {
  width: 100%;
  min-height: 40px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 8px 6px 12px;
  border: 0;
  background: transparent;
  color: var(--fg2-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: background-color 0.4s ease;
}

@media (hover: hover) {
  .mprow:hover {
    background: var(--fg2-line);
  }
}

.mprow.is-current {
  background: var(--fg2-status-info-bg);
  box-shadow: inset 3px 0 0 var(--fg2-blue);
}

.mprow.is-new {
  background: var(--fg2-status-info-bg);
}

.mprow:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}

.mprow-dot {
  flex: none;
  width: 10px;
  height: 10px;
  border-radius: 50%;
}

.mprow-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.mprow-name,
.mprow-desc {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mprow-name {
  font-size: 14px;
  line-height: 20px;
  font-weight: 650;
}

.mprow-desc {
  font-size: 12px;
  line-height: 16px;
  color: var(--fg2-muted);
}

.mprow-chev {
  flex: none;
  width: 20px;
  text-align: center;
  font-size: 18px;
  line-height: 1;
  color: var(--fg2-muted);
}
</style>
