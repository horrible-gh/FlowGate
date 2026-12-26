<template>
  <!-- one item of the header ⋯ menu (insp.js `.menu-pop button`): a card
       feature puts its own items (Run history · ■ Abort · ↻ Rerun · Stop delegation …) after the common ID Copy.
       Display only: `disabled` with a `reason` (hover title) is how an item whose operation is not
       connected yet is shown — it is never left out and never looks as if it worked. -->
  <button
    type="button"
    role="menuitem"
    class="inspector-menu-item"
    :disabled="disabled"
    :title="disabled ? (reason ?? undefined) : (hint ?? undefined)"
    :aria-disabled="disabled ? 'true' : undefined"
    data-test="inspector-menu-item"
    :data-item="item"
    @click="onClick"
  ><slot /></button>
</template>

<script setup lang="ts">
const props = withDefaults(
  defineProps<{
    /** Stable item name (data-item) for tests and styling. */
    item: string
    disabled?: boolean
    /** Why the item is disabled (hover title). */
    reason?: string | null
    /** Hover title of an enabled item. */
    hint?: string | null
  }>(),
  { disabled: false, reason: null, hint: null },
)

const emit = defineEmits<{ select: [] }>()

function onClick() {
  if (props.disabled) return
  emit('select')
}
</script>

<style scoped>
.inspector-menu-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  height: 30px;
  padding: 0 10px;
  border: 0;
  border-radius: var(--fg2-theme-r, 5px);
  background: transparent;
  color: var(--fg2-theme-text-2, #c3d3e3);
  font-size: 12px;
  text-align: left;
  white-space: nowrap;
  cursor: pointer;
}

.inspector-menu-item:hover:not(:disabled) {
  background: var(--fg2-hover, #15345a);
}

.inspector-menu-item:disabled {
  color: var(--fg2-theme-muted, #5d738b);
  cursor: not-allowed;
}
</style>
