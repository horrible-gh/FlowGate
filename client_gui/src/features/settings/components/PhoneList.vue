<template>
  <div class="fgs-rows phone-list">
    <button v-for="item in items" :key="itemKey(item)" type="button" class="phone-row" :class="{ dim: dim?.(item) }" :data-phone-row="itemKey(item)" @click="press(item)">
      <span class="phone-row-text">
        <strong>{{ name(item) }}</strong>
        <small v-if="sub?.(item)">{{ sub(item) }}</small>
      </span>
      <span v-if="value?.(item)" class="phone-row-value">{{ value(item) }}</span>
      <SettingsIcon name="chev" size="sm" />
    </button>
    <div v-if="!items.length && empty" class="fgs-empty">{{ empty }}</div>

    <ModalShell v-if="$slots.detail" :open="opened !== null" size="sm" phone-full :aria-label="opened ? name(opened) : undefined" @close="close">
      <template #header="{ titleId }">
        <header class="phone-detail-head">
          <h2 :id="titleId">{{ opened ? name(opened) : '' }}</h2>
          <button type="button" class="fgs-iconbtn" :title="t('gui.common.close')" :aria-label="t('gui.common.close')" data-testid="phone-detail-close" @click="close"><SettingsIcon name="x" /></button>
        </header>
      </template>
      <div v-if="opened" class="phone-detail" data-testid="phone-detail"><slot name="detail" :item="opened" :close="close" /></div>
    </ModalShell>
  </div>
</template>

<script setup lang="ts" generic="T">
// A wide table of the settings on the phone: each row is a name with one or two of its values. With a `detail` slot a
// press opens the rest of the values and the row's buttons over the whole screen; without one it only emits `select`,
// for a screen that has a detail of its own. The open row is found again by its key, so it follows a new read and
// closes when the row is gone.
import { computed, ref, useSlots } from 'vue'
import { useI18n } from 'vue-i18n'
import ModalShell from '@/components/ui/ModalShell.vue'
import SettingsIcon from '../SettingsIcon.vue'

const props = defineProps<{
  items: readonly T[]
  itemKey: (item: T) => string
  name: (item: T) => string
  sub?: (item: T) => string
  value?: (item: T) => string
  dim?: (item: T) => boolean
  empty?: string
}>()
const emit = defineEmits<{ select: [item: T] }>()
defineSlots<{ detail?: (scope: { item: T; close: () => void }) => unknown }>()

const { t } = useI18n()
const slots = useSlots()
const openKey = ref<string | null>(null)
const opened = computed<T | null>(() => props.items.find((item) => props.itemKey(item) === openKey.value) ?? null)

function press(item: T): void {
  if (slots.detail) openKey.value = props.itemKey(item)
  emit('select', item)
}

function close(): void {
  openKey.value = null
}
</script>

<style scoped>
.phone-row {
  box-sizing: border-box;
  width: 100%;
  min-height: 52px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  border: 0;
  border-bottom: 1px solid var(--fg2-theme-line, #22364d);
  background: transparent;
  color: var(--fg2-theme-text, #d5e3f2);
  font: inherit;
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}

.phone-row:last-of-type {
  border-bottom: 0;
}

.phone-row.dim {
  opacity: 0.55;
}

.phone-row:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}

.phone-row-text {
  flex: 1;
  min-width: 0;
}

.phone-row-text strong,
.phone-row-text small {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.phone-row-text strong {
  color: var(--fg2-theme-text, #ebf3fe);
  font-weight: 680;
}

.phone-row-text small {
  margin-top: 3px;
  color: var(--fg2-theme-muted, #94a8c0);
  font-size: 12px;
}

.phone-row-value {
  flex: 0 1 auto;
  max-width: 45%;
  overflow: hidden;
  color: var(--fg2-theme-muted, #94a8c0);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.phone-detail-head {
  flex: none;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--fg2-line);
}

.phone-detail-head h2 {
  flex: 1;
  min-width: 0;
  margin: 0;
  font-size: 16px;
  overflow-wrap: anywhere;
}

.phone-detail {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 14px;
  padding: 12px 0 20px;
  font-size: 13px;
}
</style>
