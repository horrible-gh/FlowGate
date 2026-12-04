<template>
  <ModelessShell
    ref="shell"
    :open="true"
    :title="name"
    kind="document"
    kind-color="var(--fg2-blue)"
    :initial-x="initial.x"
    :initial-y="initial.y"
    :initial-width="initial.width"
    :initial-height="initial.height"
    :min-width="Math.min(MIN_WIDTH, initial.width)"
    :min-height="Math.min(MIN_HEIGHT, initial.height)"
    v-model:minimized="minimized"
    @close="emit('close')"
  >
    <section class="fv" data-test="file-viewer" :data-file-path="path" :aria-label="path">
      <div class="fv-path" :title="path" data-test="file-viewer-path">{{ path }}</div>
      <LoadingState v-if="state === 'loading'" size="sm" :label="t('gui.designer.file_explorer.viewer_loading')" />
      <ErrorState v-else-if="state === 'error'" compact :title="t('gui.designer.file_explorer.viewer_failed')" data-test="file-viewer-error">
        <template #action>
          <Button variant="secondary" size="sm" data-test="file-viewer-retry" @click="load">{{ t('gui.common.retry') }}</Button>
        </template>
      </ErrorState>
      <EmptyState v-else-if="state !== 'ready'" compact :title="t(`gui.designer.file_explorer.viewer_${state}`)" data-test="file-viewer-notice" />
      <div v-else class="fv-code" tabindex="0" data-test="file-viewer-text">
        <pre class="fv-gutter" aria-hidden="true">{{ gutter }}</pre>
        <pre class="fv-text">{{ text }}</pre>
      </div>
    </section>
  </ModelessShell>
</template>

<script setup lang="ts">
// Read-only viewer of one Flow worktree file (files/src-content). `version` grows each time the file is opened again:
// the window comes to the front and reads the file anew.
//
// The window opens inside the viewport and stays there: on a narrow (touch) screen it is made narrower and moved in, so
// its title bar with − / × is always reachable, and a resize or a taskbar change fits it again. Its accent is the theme's
// --fg2-blue (title bar stripe and taskbar item). The file's size is asked first (HEAD, Content-Length) and a file above
// MAX_BYTES shows its notice without its body ever being requested.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useProjectStore } from '@/features/project'
import Button from '../../components/ui/Button.vue'
import EmptyState from '../../components/ui/EmptyState.vue'
import ErrorState from '../../components/ui/ErrorState.vue'
import LoadingState from '../../components/ui/LoadingState.vue'
import ModelessShell from '../../components/ui/ModelessShell.vue'
import { modelessTaskbarHeight } from '../../core/overlay/modelessRegistry'

const props = withDefaults(defineProps<{
  projectId: string
  groupId: string
  path: string
  version?: number
  index?: number
}>(), { version: 0, index: 0 })
const emit = defineEmits<{ close: [] }>()

// A larger file is not read at all (checked by size before the body); MAX_CHARS still guards a file that grew in between.
const MAX_BYTES = 2_000_000
const MAX_CHARS = 2_000_000
const WIDTH = 720
const HEIGHT = 520
const MIN_WIDTH = 320
const MIN_HEIGHT = 200
// Space kept between the window and the viewport edges.
const EDGE = 8

interface Geometry { x: number; y: number; width: number; height: number }

function within(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(value, max))
}

function viewport(): { width: number; height: number } {
  return { width: window.innerWidth, height: Math.max(0, window.innerHeight - modelessTaskbarHeight.value) }
}

// Each further viewer opens a step lower and to the right, as far as the viewport allows.
function initialGeometry(): Geometry {
  const offset = 80 + (props.index % 8) * 24
  if (typeof window === 'undefined') return { x: offset, y: offset, width: WIDTH, height: HEIGHT }
  return fitted({ x: offset, y: offset, width: WIDTH, height: HEIGHT })
}

// The same place and size, made smaller and moved only as far as the viewport needs.
function fitted(g: Geometry): Geometry {
  const view = viewport()
  const width = Math.min(g.width, Math.max(0, view.width - 2 * EDGE))
  const height = Math.min(g.height, Math.max(0, view.height - 2 * EDGE))
  return {
    x: within(g.x, EDGE, view.width - width - EDGE),
    y: within(g.y, EDGE, view.height - height - EDGE),
    width,
    height,
  }
}

const initial = initialGeometry()

const { t } = useI18n()
const projectStore = useProjectStore()
const shell = ref<InstanceType<typeof ModelessShell> | null>(null)
const minimized = ref(false)
const state = ref<'loading' | 'ready' | 'error' | 'empty' | 'binary' | 'too_large'>('loading')
const text = ref('')
let seq = 0

const name = computed(() => props.path.split('/').pop() || props.path)
const gutter = computed(() => {
  const count = text.value.split('\n').length - (text.value.endsWith('\n') ? 1 : 0)
  return Array.from({ length: Math.max(count, 1) }, (_, i) => i + 1).join('\n')
})

async function load() {
  const mine = ++seq
  state.value = 'loading'
  text.value = ''
  try {
    const size = await projectStore.loadSourceFileSize(props.projectId, props.groupId, props.path)
    if (mine !== seq) return
    if (size === 0) {
      state.value = 'empty'
      return
    }
    if (size !== null && size > MAX_BYTES) {
      state.value = 'too_large'
      return
    }
    const content = await projectStore.loadSourceFileText(props.projectId, props.groupId, props.path)
    if (mine !== seq) return
    if (!content) state.value = 'empty'
    else if (content.includes('\u0000')) state.value = 'binary'
    else if (content.length > MAX_CHARS) state.value = 'too_large'
    else {
      text.value = content
      state.value = 'ready'
    }
  } catch {
    if (mine === seq) state.value = 'error'
  }
}

watch(() => [props.projectId, props.groupId, props.path, props.version], async () => {
  minimized.value = false
  void load()
  await nextTick()
  shell.value?.bringToFront()
}, { immediate: true })

function fitViewport(): void {
  const panel = shell.value
  if (!panel) return
  const now = panel.geometry()
  const next = fitted(now)
  if (next.x !== now.x || next.y !== now.y || next.width !== now.width || next.height !== now.height) panel.setGeometry(next)
}

watch(modelessTaskbarHeight, () => { void nextTick(fitViewport) })
onMounted(() => window.addEventListener('resize', fitViewport))
onBeforeUnmount(() => window.removeEventListener('resize', fitViewport))
</script>

<style scoped>
.fv {
  display: flex;
  flex-direction: column;
  gap: 8px;
  height: 100%;
  min-height: 0;
  color: var(--fg2-text);
}

.fv-path {
  flex: none;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11.5px;
  color: var(--fg2-muted);
}

.fv-code {
  display: flex;
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-control-surface-flat);
}

.fv-code:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}

.fv-gutter,
.fv-text {
  margin: 0;
  padding: 8px 10px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  line-height: 1.5;
}

.fv-gutter {
  position: sticky;
  left: 0;
  flex: none;
  text-align: right;
  color: var(--fg2-muted-2);
  background: var(--fg2-control-surface-flat);
  border-right: 1px solid var(--fg2-line);
  user-select: none;
}

.fv-text {
  flex: 1 0 auto;
  white-space: pre;
  user-select: text;
}

@media (pointer: coarse) {
  .fv-gutter,
  .fv-text {
    font-size: 13px;
  }
}
</style>
