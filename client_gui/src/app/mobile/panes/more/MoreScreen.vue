<template>
  <div class="mscreen">
    <MobileHeader :title="title" :back-label="backLabel" @back="emit('back')" />
    <div class="mscreen-body" :class="{ 'is-fill': fill }"><slot /></div>
  </div>
</template>

<script setup lang="ts">
// One screen of the More tab: its title (with the way back) over a body that scrolls. `fill` hands the whole body to
// content that pads and scrolls itself (MoreEmbed, the notifications).
import MobileHeader from '../../MobileHeader.vue'

defineProps<{ title: string; backLabel?: string; fill?: boolean }>()
const emit = defineEmits<{ back: [] }>()
</script>

<style scoped>
.mscreen {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.mscreen-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 12px;
}

.mscreen-body.is-fill {
  overflow: hidden;
  padding: 0;
}
</style>
