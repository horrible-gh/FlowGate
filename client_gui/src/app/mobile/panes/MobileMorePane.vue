<template>
  <div class="mmore" data-test="mobile-more-pane">
    <MobileHeader :title="t('title')" />
    <div class="mmore-body">
      <button type="button" class="mmore-item" data-test="mobile-view-desktop" @click="viewDesktop">
        {{ t('view_desktop') }}
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
// The More tab; for now only "PC 화면으로 보기" (the PC screen, the Designer included, on the same address).
import { useRouter } from 'vue-router'
import { useDevice } from '@/core/device'
import MobileHeader from '../MobileHeader.vue'
import { useMobileMessages } from '../mobileMessages'

defineProps<{ active: boolean }>()

const t = useMobileMessages('more', {
  ko: { title: '더보기', view_desktop: 'PC 화면으로 보기' },
  en: { title: 'More', view_desktop: 'View PC screen' },
  ja: { title: 'その他', view_desktop: 'PC 画面で表示' },
})

const device = useDevice()
const router = useRouter()

// Requirement 3.1-6: "PC 화면으로 보기" opens the Designer at once, not the PC screen of whatever route the mobile frame
// sat on (its home is `/`, the PC Dashboard). The choice is stored first, so the router's mobile guard lets the
// Designer route through; the Designer then shows the Project the mobile frame had open.
function viewDesktop(): void {
  device.setView('desktop')
  void router.push('/designer').catch(() => undefined)
}
</script>

<style scoped>
.mmore {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.mmore-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 12px;
}

.mmore-item {
  width: 100%;
  min-height: 48px;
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

.mmore-item:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 2px;
}
</style>
