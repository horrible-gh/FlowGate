<template>
  <div v-if="!phone || shown.length" class="subnav-inner" :class="{ 'is-phone': phone }">
    <RouterLink v-if="back && !phone" :to="back.to" class="subnav-back">
      <SettingsIcon name="back" size="sm" />{{ back.label }}
    </RouterLink>
    <div v-if="title" class="subnav-head">
      <slot name="mark">
        <span class="fgs-tico sm" :class="headTone"><SettingsIcon :name="headIcon" /></span>
      </slot>
      <h3>{{ title }}</h3>
    </div>
    <slot name="head" />
    <div class="subnav-list" :class="{ grouped }">
      <template v-for="item in shown" :key="item.key">
        <div v-if="item.group" class="subnav-group">{{ item.group }}</div>
        <component
          :is="item.to && !item.disabled ? RouterLinkComp : 'button'"
          v-else
          :to="item.to && !item.disabled ? item.to : undefined"
          :type="item.to && !item.disabled ? undefined : 'button'"
          class="subitem"
          :class="{ on: item.key === active, disabled: item.disabled }"
          :aria-current="item.key === active ? 'page' : undefined"
          :aria-disabled="item.disabled || undefined"
          :title="item.disabled ? notReady : undefined"
          :data-subnav="item.key"
          @click="!item.to && !item.disabled && emit('select', item.key)"
        >
          <SettingsIcon :name="item.icon!" />
          <span>{{ item.label }}</span>
          <span v-if="item.badge" class="subitem-badge" data-testid="subnav-badge">{{ item.badge }}</span>
        </component>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
// The pages of one settings scope, drawn under that scope in the settings navigation
// (SettingsNav; mockup ⑩). An item with `to` is a route link, an item without
// one emits `select` (in-page tabs), a disabled item is a scope that is not part of this step
// ("coming soon"), a `group` item is a small heading with a line after it, and the items of such a
// list are indented under it. `title` (with the `mark` slot) and `back` are only used by the retired
// Workspace views; the `head` slot holds a picker above the items.
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { useI18n } from 'vue-i18n'
import SettingsIcon from '../SettingsIcon.vue'
import type { SettingsIconName } from '../icons'
import { usePhoneFrame } from './phoneFrame'

export interface SubnavItem {
  key: string
  label?: string
  icon?: SettingsIconName
  to?: string
  disabled?: boolean
  /** A group heading row instead of an item. */
  group?: string
  /** Small amber count after the label (System: start-time values waiting for a restart). */
  badge?: number
}

const props = withDefaults(
  defineProps<{
    title?: string
    items: SubnavItem[]
    active: string
    headIcon?: SettingsIconName
    headTone?: string
    back?: { to: string; label: string } | null
  }>(),
  { title: '', headIcon: 'globe', headTone: '', back: null },
)

const emit = defineEmits<{ select: [key: string] }>()
const { t } = useI18n()
const RouterLinkComp = RouterLink
// The phone opens the pages from its own list and has its own way back: only the tabs inside a page are left here.
const phone = usePhoneFrame() !== null
const shown = computed(() => (phone ? props.items.filter((item) => !item.to && !item.group && !item.disabled) : props.items))
const grouped = computed(() => shown.value.some((item) => item.group))
const notReady = computed(() => t('gui.settings.not_ready'))
</script>

<style scoped>
.subnav-back {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  font-size: 12px;
  color: var(--fg2-theme-muted, #83a5c8);
  border-radius: 8px;
}

.subnav-back:hover {
  color: var(--fg2-theme-text, #cbe0f6);
  background: var(--fg2-hover, #132b44);
}

.subnav-head {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 6px 10px 8px;
}

.subnav-head h3 {
  margin: 0;
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.subnav-group {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 0 6px 2px;
  color: color-mix(in srgb, var(--fg2-theme-muted, #91a4bb) 88%, var(--fg2-side, #0a1a2c));
  font-size: var(--fg2-theme-fs-xs, 10.5px);
  font-weight: 500;
}

.subnav-group::after {
  content: "";
  flex: 1;
  height: 1px;
  background: var(--fg2-theme-line-strong, #22405f);
}

.subitem + .subnav-group {
  margin-top: 14px;
}

.subitem {
  display: flex;
  align-items: center;
  gap: 9px;
  width: 100%;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--fg2-theme-text-2, #9db0c4);
  font: inherit;
  font-size: 13px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
}

.subitem :deep(.fgs-icon) {
  width: 16px;
  height: 16px;
}

.subitem:hover:not(.disabled) {
  background: var(--fg2-hover, #132b44);
  color: var(--fg2-theme-text, #e7f2ff);
}

.subitem.on {
  background: var(--fg2-selected, #173a61);
  border-color: var(--fg2-accent, #265e9d);
  color: var(--fg2-theme-text, #eef7ff);
}

.subitem-badge {
  margin-left: auto;
  min-width: 18px;
  padding: 0 5px;
  border-radius: 9px;
  background: var(--fg2-theme-warn-bg, #3a2c10);
  color: var(--fg2-theme-warn, #f2be55);
  font-size: 11px;
  font-weight: 800;
  line-height: 18px;
  text-align: center;
}

.subitem.disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.subnav-inner.is-phone {
  margin-bottom: 12px;
}

.subnav-inner.is-phone .subnav-list {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.subnav-inner.is-phone .subitem {
  width: auto;
  min-height: 36px;
  border-color: var(--fg2-theme-line-strong, #22405f);
}

/* Narrower screens hide the headings and wrap the items, so nothing is indented there. */
@media (min-width: 781px) {
  .subnav-list.grouped .subitem {
    width: calc(100% - 12px);
    margin-left: 12px;
  }
}

/* The settings navigation is at its narrowest here: the indented labels get their width back from the space around them. */
@media (min-width: 781px) and (max-width: 1080px) {
  .subnav-list.grouped {
    margin-left: -10px;
  }

  .subnav-list.grouped .subitem {
    padding-right: 4px;
  }
}

@media (max-width: 780px) {
  .subnav-list {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
  }

  .subnav-list .subnav-group {
    display: none;
  }

  .subitem {
    width: auto;
    border-color: var(--fg2-theme-line-strong, #22405f);
  }
}
</style>
