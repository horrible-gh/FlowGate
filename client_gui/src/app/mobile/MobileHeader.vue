<template>
  <header class="mhead">
    <button v-if="backLabel" type="button" class="mhead-back" :aria-label="backLabel" :title="backLabel" @click="emit('back')">
      <span aria-hidden="true">‹</span>
    </button>
    <h1 class="mhead-title">{{ title }}</h1>
    <slot />
  </header>
</template>

<script setup lang="ts">
defineProps<{ title: string; backLabel?: string }>()
const emit = defineEmits<{ back: [] }>()
</script>

<style scoped>
.mhead {
  flex: none;
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 44px;
  padding: 4px 8px;
  border-bottom: 1px solid var(--fg2-line);
  background: var(--fg2-panel);
}

/* F91-13: a 32px back button; the transparent ::after keeps a 44px touch area. */
.mhead-back {
  position: relative;
  flex: none;
  width: 32px;
  height: 32px;
  border: 0;
  border-radius: var(--fg2-control-radius);
  background: transparent;
  color: var(--fg2-text);
  font-size: 24px;
  line-height: 1;
  cursor: pointer;
}

.mhead-back::after {
  content: '';
  position: absolute;
  inset: -6px;
}

.mhead-title {
  flex: 1;
  min-width: 0;
  margin: 0 0 0 6px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fg2-fs-title);
  font-weight: 750;
}

.mhead-back:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}
</style>
