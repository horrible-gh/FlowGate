<template>
  <!-- the image of a file preview: fitted to its place, pressing it opens the original large (ImageViewer).
       The large view closes with the preview, as both read the same blob address. -->
  <button
    type="button"
    class="pvimg"
    data-test="preview-image-enlarge"
    :title="t('gui.conversation.image.enlarge', { name })"
    :aria-label="t('gui.conversation.image.enlarge', { name })"
    @click="enlarged = true"
  >
    <img v-bind="$attrs" class="pvimg-pic" :src="src" :alt="name" :style="maxHeight ? { maxHeight: `${maxHeight}px` } : undefined" />
  </button>
  <ImageViewer v-if="enlarged" zoomable :images="[{ id: name, url: src, name }]" :index="0" @close="enlarged = false" />
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import ImageViewer from './ImageViewer.vue'

defineOptions({ inheritAttrs: false })

defineProps<{
  src: string
  /** The file name: the image's text, and the name the large view saves it under. */
  name: string
  /** The height limit of the small image in px; without one only the width is limited. */
  maxHeight?: number
}>()

const { t } = useI18n()
const enlarged = ref(false)
</script>

<style scoped>
.pvimg {
  display: block;
  max-width: 100%;
  padding: 0;
  border: 0;
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  cursor: zoom-in;
}

.pvimg:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

.pvimg-pic {
  display: block;
  max-width: 100%;
  border-radius: var(--fg2-control-radius-sm);
}
</style>
