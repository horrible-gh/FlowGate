<template>
  <!-- the images of one message: a row of thumbnails under its text; pressing one opens the
       original large (ImageViewer). The bytes are fetched through the signed-in session
       and shown from a blob address — the content address is never put on `<img src>` and no token is put on a URL. -->
  <div class="tl-imgs" data-test="tl-images">
    <button
      v-for="(image, index) in images"
      :key="image.imageId"
      type="button"
      class="tl-img"
      :class="`is-${stateOf(image.imageId)}`"
      data-test="tl-image"
      :data-state="stateOf(image.imageId)"
      :aria-label="t('gui.conversation.image.open', { n: index + 1, total: images.length })"
      :disabled="stateOf(image.imageId) === 'loading'"
      @click="onThumb(image, index)"
    >
      <img v-if="urls[image.imageId]" class="tl-img-pic" @contextmenu.stop :src="urls[image.imageId]" :alt="t('gui.conversation.image.alt', { n: index + 1 })" />
      <span v-else-if="stateOf(image.imageId) === 'failed'" class="tl-img-note" data-test="tl-image-failed">{{ t('gui.conversation.image.load_failed') }}</span>
      <span v-else class="tl-img-note" aria-hidden="true">…</span>
    </button>

    <ImageViewer
      v-if="openIndex !== null && openImage"
      :images="viewerImages"
      :index="openIndex"
      @update:index="openIndex = $event"
      @close="close"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { fetchMessageImageBlob } from './api'
import ImageViewer from './ImageViewer.vue'
import type { TurnImage } from './types'

const props = defineProps<{ images: readonly TurnImage[] }>()

const { t } = useI18n()

type LoadState = 'loading' | 'ready' | 'failed'
const urls = ref<Record<string, string>>({})
const states = ref<Record<string, LoadState>>({})
const stateOf = (id: string): LoadState => states.value[id] ?? 'loading'

const openIndex = ref<number | null>(null)
const openImage = computed(() => (openIndex.value === null ? null : props.images[openIndex.value] ?? null))
const EXTENSIONS: Record<string, string> = { 'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp', 'image/gif': 'gif' }
const viewerImages = computed(() =>
  props.images.map((image) => {
    const extension = EXTENSIONS[image.mediaType]
    return { id: image.imageId, url: urls.value[image.imageId] ?? null, name: extension ? `${image.imageId}.${extension}` : image.imageId }
  }),
)
let alive = true

function makeUrl(blob: Blob): string | null {
  return typeof URL.createObjectURL === 'function' ? URL.createObjectURL(blob) : null
}

function drop(id: string): void {
  const url = urls.value[id]
  if (url && typeof URL.revokeObjectURL === 'function') URL.revokeObjectURL(url)
  const { [id]: _gone, ...rest } = urls.value
  urls.value = rest
}

async function load(image: TurnImage): Promise<void> {
  states.value = { ...states.value, [image.imageId]: 'loading' }
  try {
    const url = makeUrl(await fetchMessageImageBlob(image.url))
    if (!alive || !props.images.some((i) => i.imageId === image.imageId)) {
      if (url && typeof URL.revokeObjectURL === 'function') URL.revokeObjectURL(url)
      return
    }
    if (url) urls.value = { ...urls.value, [image.imageId]: url }
    states.value = { ...states.value, [image.imageId]: url ? 'ready' : 'failed' }
  } catch {
    if (alive) states.value = { ...states.value, [image.imageId]: 'failed' }
  }
}

watch(
  () => props.images.map((image) => image.imageId).join('|'),
  () => {
    const ids = new Set(props.images.map((image) => image.imageId))
    for (const id of Object.keys(urls.value)) if (!ids.has(id)) drop(id)
    for (const image of props.images) if (!(image.imageId in states.value)) void load(image)
    if (openIndex.value !== null && openIndex.value >= props.images.length) close()
  },
  { immediate: true },
)

function onThumb(image: TurnImage, index: number): void {
  // A thumbnail that did not load is tried again by pressing it; a loaded one opens large.
  if (stateOf(image.imageId) === 'failed') {
    void load(image)
    return
  }
  openIndex.value = index
}

function close(): void {
  openIndex.value = null
}

onBeforeUnmount(() => {
  alive = false
  for (const id of Object.keys(urls.value)) drop(id)
})
</script>

<style scoped>
.tl-imgs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
}

.tl-img {
  width: 96px;
  height: 72px;
  padding: 0;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-control-surface);
  overflow: hidden;
  cursor: zoom-in;
  display: grid;
  place-items: center;
  color: var(--fg2-muted);
  font-size: 11px;
}

.tl-img.is-failed {
  cursor: pointer;
  border-color: var(--fg2-status-danger-border);
  color: var(--fg2-status-danger-fg);
}

.tl-img.is-loading {
  cursor: progress;
}

.tl-img:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

.tl-img-pic {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.tl-img-note {
  padding: 4px;
  text-align: center;
}
</style>
