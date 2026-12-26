<template>
  <ul class="mrows">
    <li v-for="row in rows" :key="row.key">
      <component
        :is="plain ? 'div' : 'button'"
        :type="plain ? undefined : 'button'"
        class="mrow"
        :class="{ 'is-danger': row.danger, 'is-plain': plain }"
        :data-test="row.test ?? `mobile-more-open-${row.key}`"
        @click="press(row.key)"
      >
        <span class="mrow-label">{{ row.label }}</span><small v-if="row.note" class="mrow-note">{{ row.note }}</small><span v-if="!plain && !row.action" class="mrow-chev" aria-hidden="true">›</span>
      </component>
    </li>
  </ul>
</template>

<script setup lang="ts">
// A block of rows of the More tab and its inner screens. A row opens a screen (›) unless it is an `action`; `plain` rows
// are names only and cannot be pressed.
export interface MoreRow {
  key: string
  label: string
  action?: boolean
  danger?: boolean
  /** A short state after the name (e.g. an inactive project). */
  note?: string
  /** The row's `data-test`, when it is not the one of its key. */
  test?: string
}

const props = defineProps<{ rows: readonly MoreRow[]; plain?: boolean }>()
const emit = defineEmits<{ select: [key: string] }>()

function press(key: string): void {
  if (!props.plain) emit('select', key)
}
</script>

<style scoped>
.mrows {
  display: grid;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.mrows + .mrows {
  margin-top: 16px;
}

/* 36px rows, 8px apart; a transparent ::after keeps a 44px touch area without overlapping the next row. */
.mrow {
  position: relative;
  box-sizing: border-box;
  width: 100%;
  min-height: 36px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 0 14px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-control-surface);
  color: var(--fg2-text);
  font: inherit;
  font-size: var(--fg2-fs-body);
  text-align: left;
  cursor: pointer;
}

.mrow.is-plain {
  cursor: default;
}

.mrow:not(.is-plain)::after {
  content: '';
  position: absolute;
  inset: -5px -1px; /* 1px border: 44px high, as wide as the row */
}

.mrow.is-danger {
  color: var(--fg2-status-danger-fg);
}

.mrow-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mrow-note {
  flex: none;
  margin-left: auto;
  color: var(--fg2-text-3);
  font-size: var(--fg2-fs-sub);
}

.mrow-chev {
  flex: none;
  color: var(--fg2-text-3);
  font-size: 20px;
}

.mrow:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 2px;
}
</style>
