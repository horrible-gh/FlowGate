<template>
  <!-- the composer's compact AI picker: the selected
       provider's name on a small button, the project's providers in a popover above it.
       The list is the providers call as is; nothing here is a fixed model list. -->
  <div ref="rootEl" class="cmp-model">
    <button
      type="button"
      class="cmp-model-btn"
      data-test="conv-provider-btn"
      aria-haspopup="listbox"
      :title="label"
      :aria-label="`${t('gui.conversation.composer.provider')}: ${label}`"
      :aria-expanded="open"
      :disabled="disabled || providers.length === 0"
      @click="toggle"
    >
      <span class="cmp-model-mark" aria-hidden="true">◆</span>
      <span class="cmp-model-name" data-test="conv-provider-name">{{ label }}</span>
      <span class="cmp-model-arrow" aria-hidden="true">▾</span>
    </button>
    <div v-if="open" class="cmp-model-pop" role="listbox" data-test="conv-provider-pop" :aria-label="t('gui.conversation.composer.provider')">
      <button
        v-for="p in providers"
        :key="p.id"
        type="button"
        role="option"
        class="cmp-model-opt"
        :class="{ 'is-on': p.id === selectedId }"
        :aria-selected="p.id === selectedId"
        :title="p.name"
        data-test="conv-provider-option"
        :data-provider-id="p.id"
        @click="pick(p.id)"
      >
        <span class="cmp-model-opt-name">{{ p.name }}</span>
        <span class="cmp-model-check" aria-hidden="true">✓</span>
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { usePopover } from './popover'
import type { ChatProvider } from './types'

const props = defineProps<{
  providers: readonly ChatProvider[]
  selectedId: string
  status: string
  disabled?: boolean
}>()

const emit = defineEmits<{ select: [providerId: string] }>()

const { t } = useI18n()

const rootEl = ref<HTMLElement | null>(null)
const { open, toggle, close } = usePopover(rootEl)

const label = computed(() => {
  const selected = props.providers.find((p) => p.id === props.selectedId)
  if (selected) return selected.name
  if (props.status === 'loading') return t('gui.conversation.composer.provider_loading')
  if (props.status === 'error') return t('gui.conversation.composer.provider_failed')
  return t('gui.conversation.composer.provider_none')
})

function pick(providerId: string): void {
  close()
  if (providerId !== props.selectedId) emit('select', providerId)
}
</script>

<style scoped>
.cmp-model {
  position: relative;
  flex: 0 1 92px;
  min-width: 52px;
}

.cmp-model-btn {
  width: 100%;
  height: 27px;
  min-width: 0;
  padding: 0 7px;
  display: flex;
  align-items: center;
  gap: 5px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-control-surface);
  color: var(--fg2-text);
  font: inherit;
  font-size: 10px;
  font-weight: 700;
  cursor: pointer;
}

.cmp-model-btn:hover:not(:disabled),
.cmp-model-btn[aria-expanded='true'] {
  border-color: var(--fg2-control-hover-border);
}

.cmp-model-btn:disabled {
  cursor: not-allowed;
  opacity: var(--fg2-control-disabled-opacity);
}

.cmp-model-mark {
  flex: 0 0 auto;
  color: var(--fg2-violet);
  font-size: 11px;
}

.cmp-model-name {
  min-width: 0;
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  text-align: left;
}

.cmp-model-arrow {
  flex: 0 0 auto;
  color: var(--fg2-muted-2);
  font-size: 9px;
}

.cmp-model-pop {
  position: absolute;
  left: 0;
  bottom: calc(100% + 4px);
  z-index: 30;
  /* wide enough for a full provider name; a longer one wraps instead of being cut.
     The picker is the first item of the composer row, so the popover starts at the composer's
     content edge; 100cqw (the composer is an inline-size container) keeps its right edge inside
     the panel instead of past the screen edge (360px in a ~300px panel ran ~69px off-screen). */
  box-sizing: border-box;
  width: max-content;
  min-width: min(220px, 100cqw);
  max-width: min(360px, 100cqw);
  max-height: 260px;
  overflow: auto;
  padding: 5px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-panel);
  box-shadow: var(--fg2-overlay-shadow);
}

.cmp-model-opt {
  width: 100%;
  min-height: 32px;
  padding: 6px 8px;
  display: flex;
  align-items: center;
  gap: 7px;
  border: 0;
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: var(--fg2-text);
  text-align: left;
  font: inherit;
  font-size: 12px;
  line-height: 1.35;
  cursor: pointer;
}

.cmp-model-opt:hover {
  background: var(--fg2-status-info-bg);
}

/* The selected provider is told apart from a hovered one: its own border, weight and check. */
.cmp-model-opt.is-on {
  background: var(--fg2-status-info-bg);
  box-shadow: inset 0 0 0 1px var(--fg2-status-info-border);
  font-weight: 700;
}

.cmp-model-opt-name {
  min-width: 0;
  flex: 1;
  white-space: normal;
  overflow-wrap: anywhere;
}

.cmp-model-check {
  flex: 0 0 auto;
  color: var(--fg2-status-info-fg);
  font-size: 13px;
  visibility: hidden;
}

.cmp-model-opt.is-on .cmp-model-check {
  visibility: visible;
}

.cmp-model-btn:focus-visible,
.cmp-model-opt:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

/* F91-10: composer narrower than 420px — an icon button (◆, small ▾ bottom right); the name stays in title / aria-label.
   Touch devices make it 32×32 (44px touch area) in ConversationComposer.vue. */
@container (max-width: 419.98px) {
  .cmp-model {
    flex: 0 0 auto;
    min-width: 0;
  }

  .cmp-model-btn {
    position: relative;
    width: 30px;
    padding: 0;
    justify-content: center;
  }

  .cmp-model-name {
    display: none;
  }

  .cmp-model-arrow {
    position: absolute;
    right: 3px;
    bottom: 1px;
    font-size: 8px;
    line-height: 1;
  }
}
</style>
