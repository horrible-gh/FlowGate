import type { FileSet } from '@testkit/rules/fakeTree'

// Small trees shaped like the Inspector folder, with the violations the Inspector rules must catch and with clean
// counterparts that must pass. Paths are relative to the root the rule is run on; `under` moves a tree into a folder.

type Files = Record<string, string>

export const under = (prefix: string, files: Files): Files => Object.fromEntries(Object.entries(files).map(([path, text]) => [`${prefix}${path}`, text]))

const MESSAGES = `export default {
  ko: { title: '샘플', reason: { read_only_conflict: '충돌 중이라 바꿀 수 없습니다.', read_only_revision: '실행 보기에서는 바꿀 수 없습니다.' } },
  en: { title: 'Sample', reason: { read_only_conflict: 'Read only: ownership conflict.', read_only_revision: 'Read only in the run view.' } },
  ja: { title: 'サンプル', reason: { read_only_conflict: '競合中のため変更できません。', read_only_revision: '実行ビューでは変更できません。' } },
}
`

const TITLE_TAB = (extraImports = '') => `<template>
  <p>{{ target.title }}</p>
</template>

<script setup lang="ts">
${extraImports}defineProps<{ target: { title: string } }>()
</script>
`

const register = (key: string, order: number, tabName: string, options: { imports?: string; after?: string } = {}) => `import type { InspectorRegistration } from '../../inspectorRegistry'
${options.imports ?? ''}import messages from './messages'
import ${tabName} from './${tabName}.vue'

export default {
  key: '${key}',
  order: ${order},
  requiresDocument: true,
  tab: { key: 'documents', component: ${tabName} },
  messages,
} satisfies InspectorRegistration
${options.after ?? ''}`

/** An Inspector root that follows every rule, with one feature of each file kind. */
export const cleanInspector = (): Files => ({
  'parts/SampleBadge.vue': `<template>
  <Badge>{{ label }}</Badge>
</template>

<script setup lang="ts">
import Badge from '../../../../components/ui/Badge.vue'

defineProps<{ label: string }>()
</script>
`,
  'features/sample/messages.ts': MESSAGES,
  'features/sample/register.ts': `import type { InspectorRegistration } from '../../inspectorRegistry'
import messages from './messages'
import SampleTab from './SampleTab.vue'

export default {
  key: 'sample',
  order: 410,
  requiresDocument: true,
  cardKinds: ['test'],
  docTypes: ['TS', 'TSR'],
  ownerships: ['v01', 'graph'],
  tab: { key: 'documents', component: SampleTab },
  messages,
} satisfies InspectorRegistration
`,
  'features/sample/SampleTab.vue': `<template>
  <InspectorPaneState v-if="state.loading" state="loading" />
  <section v-else>
    <InspectorStatusChip :label="t('gui.inspector.sample.title')" />
    <InspectorReason v-if="availability.reason" :text="t(\`gui.inspector.sample.\${availability.reason}\`)" />
    <Button :disabled="!availability.enabled" @click="open">{{ target.title }}</Button>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../../../../components/ui/Button.vue'
import InspectorPaneState from '../../parts/InspectorPaneState.vue'
import InspectorReason from '../../parts/InspectorReason.vue'
import InspectorStatusChip from '../../parts/InspectorStatusChip.vue'
import type { InspectorTarget } from '../../inspectorTarget'
import { sampleAvailability } from './sampleModel'
import { useSample } from './useSample'

const props = defineProps<{ target: InspectorTarget }>()
const { t } = useI18n()
const { state, open } = useSample(computed(() => props.target))
const availability = computed(() => sampleAvailability(props.target))
</script>
`,
  'features/sample/sampleModel.ts': `import type { InspectorTarget } from '../../inspectorTarget'
import { sampleReason } from './sampleReasonModel'

export function sampleAvailability(target: InspectorTarget) {
  const reason = sampleReason(target)
  return { visible: true, enabled: reason === null, reason }
}
`,
  'features/sample/sampleReasonModel.ts': `import type { InspectorTarget } from '../../inspectorTarget'

export function sampleReason(target: InspectorTarget): string | null {
  if (target.readOnly === 'conflict') return 'reason.read_only_conflict'
  if (target.readOnly === 'revision') return 'reason.read_only_revision'
  return null
}
`,
  'features/sample/useSample.ts': `import { inject, reactive, type Ref } from 'vue'
import { useCurrentUser } from '@/core/auth/currentUser'
import { INSPECTOR_HOST } from '../../inspectorHost'
import type { InspectorTarget } from '../../inspectorTarget'

export function useSample(target: Ref<InspectorTarget>) {
  const host = inject(INSPECTOR_HOST)
  const state = reactive({ loading: false, admin: useCurrentUser() !== null })
  return { state, open: () => host?.request({ kind: 'select-node', nodeId: target.value.nodeId }) }
}
`,
})

/** An Inspector root that breaks one rule in each place (a stray file, the Frame, a part, and five feature folders). */
export const boundaryInspector = (): Files => ({
  'stray.ts': 'export const stray = 1\n',
  'DesignerInspector.vue': `<template>
  <section />
</template>

<script setup lang="ts">
import { useProjectStore } from '@/features/project'
import StatusChip from './parts/StatusChip.vue'

void useProjectStore
void StatusChip
void fetch('/api/v1/documents')
</script>
`,
  'parts/BadPart.vue': `<template>
  <p />
</template>

<script setup lang="ts">
import { getRequest } from '@shared/api'

void getRequest
</script>
`,
  'features/alpha/messages.ts': MESSAGES,
  'features/alpha/register.ts': register('alpha', 500, 'AlphaTab'),
  'features/alpha/AlphaTab.vue': `<template>
  <p />
</template>

<script setup lang="ts">
import { betaAvailability } from '../beta/betaModel'

void betaAvailability
</script>
`,
  'features/beta/messages.ts': MESSAGES,
  'features/beta/register.ts': register('beta', 600, 'BetaTab'),
  'features/beta/BetaTab.vue': TITLE_TAB(),
  'features/beta/betaModel.ts': `import { computed } from 'vue'
import { fetchDocument } from '@/features/document'

export const betaAvailability = computed(() => fetchDocument)
`,
  'features/gamma/messages.ts': MESSAGES,
  'features/delta/messages.ts': MESSAGES,
  'features/delta/register.ts': register('delta', 700, 'DeltaTab'),
  'features/delta/DeltaTab.vue': TITLE_TAB(),
  'features/delta/deltaStore.ts': 'export const store = 1\n',
  'features/delta/nested/helper.ts': 'export const helper = 1\n',
  'features/delta/useDelta.ts': `import { useProjectStore } from '@/features/project'

export const useDelta = () => useProjectStore()
`,
  'features/epsilon/messages.ts': MESSAGES,
  'features/epsilon/register.ts': register('epsilon', 800, 'EpsilonTab', {
    imports: "import { inspectorRegistry } from '../../inspectorRegistry'\n",
    after: '\nvoid inspectorRegistry\n',
  }),
  'features/epsilon/EpsilonTab.vue': TITLE_TAB(),
})

const SAMPLE_MESSAGES = `export default {
  ko: { title: '샘플' },
  en: { title: 'Sample' },
  ja: { title: 'サンプル' },
}
`

/** A src/features tree where the Designer reads the document feature through its index only. */
export const cleanDocumentFeatures = (): Files => ({
  'designer/center/reader.ts': `import { documentRead } from '@/features/document'

export const readDocument = (docId: string) => documentRead(docId)
`,
  'designer/inspector/features/sample/messages.ts': SAMPLE_MESSAGES,
  'designer/inspector/features/sample/register.ts': register('sample', 900, 'SampleTab'),
  'designer/inspector/features/sample/SampleTab.vue': `<template>
  <p>{{ resource.data.value?.title }}</p>
</template>

<script setup lang="ts">
import type { InspectorTarget } from '../../inspectorTarget'
import { useSample } from './useSample'

const props = defineProps<{ target: InspectorTarget }>()
const resource = useSample(() => props.target)
</script>
`,
  'designer/inspector/features/sample/useSample.ts': `import { documentRead } from '@/features/document'
import type { InspectorTarget } from '../../inspectorTarget'
import { useInspectorResource } from '../../useInspectorResource'

export function useSample(target: () => InspectorTarget) {
  return useInspectorResource({ target, read: documentRead, events: ['doc_review_status_changed'] })
}
`,
  'document/index.ts': `// The public surface: export * lines only.
export * from './documentError'
export * from './api/document'
`,
  'document/documentError.ts': `import { normalizeApiError } from '@shared/apiErrors'

export const documentErrorOf = (error: unknown) => normalizeApiError(error).status
`,
  'document/api/document.ts': `import { getRequest } from '@shared/api'
import { documentErrorOf } from '../documentError'

export async function documentRead(docId: string) {
  try {
    return (await getRequest(\`/api/v1/documents/\${docId}\`)).data
  } catch (error) {
    throw documentErrorOf(error)
  }
}
`,
})

/** A src/features tree that breaks the document rules: a deep import, a relative import, transport in a feature, a screen. */
export const boundaryDocumentFeatures = (): Files => ({
  'designer/center/peek.ts': `import { reviewApprove } from '../../document/api/review'

export const peek = reviewApprove
`,
  'designer/center/rootPeek.ts': `import { documentRead } from '../../document'

export const rootPeek = documentRead
`,
  'designer/inspector/features/zeta/messages.ts': `void fetch('/api/v1/documents')

export default {
  ko: { title: '제타' },
  en: { title: 'Zeta' },
  ja: { title: 'ゼータ' },
}
`,
  'designer/inspector/features/zeta/register.ts': `import type { InspectorRegistration } from '../../inspectorRegistry'
import { getRequest } from '@shared/api'
import messages from './messages'
import ZetaTab from './ZetaTab.vue'

void getRequest

export default {
  key: 'zeta',
  order: 910,
  requiresDocument: true,
  tab: { key: 'documents', component: ZetaTab },
  messages,
} satisfies InspectorRegistration
`,
  'designer/inspector/features/zeta/ZetaTab.vue': `<template>
  <p />
</template>

<script setup lang="ts">
import axios from 'axios'

void axios.get('/api/v1/q')
</script>
`,
  'designer/inspector/features/zeta/useZeta.ts': `import { qaList } from '@/features/document/api/qa'

export const useZeta = () => qaList
`,
  'document/DocumentCard.vue': '<template>\n  <p />\n</template>\n',
  'document/index.ts': `export * from './api/qa'
export * from 'vue'
export { documentRead } from './api/document'
`,
  'document/api/attachments.ts': `import axios from 'axios'

export const attachmentsList = (docId: string) => axios.get(\`/api/v1/documents/\${docId}/attachments\`)
`,
  'document/api/document.ts': `import { getRequest } from '@shared/api'

export const documentRead = (docId: string) => getRequest(\`/api/v1/documents/\${docId}\`)
`,
  'document/api/qa.ts': `import { ref } from 'vue'
import { useProjectStore } from '@/features/project'

export const qaList = ref([])
export const qaStore = useProjectStore
`,
  'document/api/review.ts': `import type { InspectorTarget } from '../../designer/inspector/inspectorTarget'

export const reviewApprove = (target: InspectorTarget) => target.docId
`,
})

/** An Inspector root where every document open goes through openDocument.ts and no tab is opened. */
export const cleanOpenInspector = (): Files => ({
  'openDocument.ts': `// The document opens in the in-tab document window; no browser tab is opened.
import { openDocumentWindow } from '@/features/documentWindow'

export function openDocument(docId: string, mode: 'view' | 'edit' = 'view'): void {
  openDocumentWindow(docId, mode)
}
`,
  'features/sample/useSample.ts': `// A feature opens a document through openDocument only.
import { openDocument } from '../../openDocument'

export function useSample(docId: string) {
  return { open: () => openDocument(docId) }
}
`,
})

/** An Inspector root that opens a browser tab in three places and whose openDocument.ts does not open the document window. */
export const boundaryOpenInspector = (): Files => ({
  'openDocument.ts': `// openDocument.ts itself may not open a browser tab either, with or without the opener setting.
export function openDocument(docId: string): void {
  window.open(\`/main/?doc=\${encodeURIComponent(docId)}\`, '_blank', 'noopener')
}

export function openDocumentWithOpener(docId: string): void {
  window.open(\`/main/?doc=\${encodeURIComponent(docId)}\`, '_blank')
}
`,
  'features/omega/useOmega.ts': `// A feature opening a tab itself, even with the opener setting.
export function useOmega(docId: string) {
  return { open: () => window.open(\`/main/?doc=\${docId}\`, '_blank', 'noopener') }
}
`,
  'parts/LinkPart.vue': `<!-- A part opening a tab through globalThis. -->
<template>
  <button type="button" @click="go">open</button>
</template>

<script setup lang="ts">
const props = defineProps<{ url: string }>()
const go = () => globalThis.open(props.url)
</script>
`,
})

/** Feature files that name an undecided feature: two calls and one template handler. A comment that names one is not source. */
export const undecidedInspector = (): Files => ({
  'features/one/useOne.ts': `// A composable that operates an undecided feature: the call is the violation, the word 'memo' is not.
function delegateSave(text: string): string {
  return text
}

export function useOne(): string {
  // a delegation is saved here (a comment naming delegateSave( is not source)
  return delegateSave('x')
}
`,
  'features/one/messages.ts': `export default {
  ko: { title: '하나', memo: { label: '메모' } },
  en: { title: 'One', memo: { label: 'Memo' } },
  ja: { memo: { label: 'メモ' } },
}
`,
  'features/tscRunner/TscRunnerTab.vue': `<template>
  <!-- A template handler that runs an undecided feature. -->
  <p>{{ target.title }}</p>
  <button type="button" @click="startTsc">run</button>
</template>

<script setup lang="ts">
defineProps<{ target: { title: string } }>()

function startTsc(): void {
  // the handler is the violation; its body is not read
}
</script>
`,
  'features/tscRunner/useTscRunner.ts': `// A composable that runs an undecided feature.
function tscRun(id: string): string {
  return id
}

export function useTscRunner(): string {
  return tscRun('c1')
}
`,
})

const message = (title: string | null) => ({
  ko: { title: title ?? '샘플', reason: { read_only_conflict: '충돌' } },
  en: { title: 'Sample', reason: { read_only_conflict: 'conflict' } },
  ja: { title: 'サンプル', reason: { read_only_conflict: '競合' } },
})

/** register.ts modules (path -> module) that break the registry contract, and a locale whose keys differ from Korean. */
export const brokenRegistrations = (): Record<string, unknown> => ({
  'features/one/register.ts': {
    default: {
      key: 'one', order: 10, requiresDocument: true, tab: { key: 'documents', component: {} },
      messages: { ko: { title: '하나', memo: { label: '메모' } }, en: { title: 'One', memo: { label: 'Memo' } }, ja: { memo: { label: 'メモ' } } },
    },
  },
  'features/two/register.ts': { default: { key: 'one', order: 10, requiresDocument: true, tab: { key: 'documents', component: {} }, messages: message(null) } },
  'features/three/register.ts': {
    default: {
      key: 'three', order: 30, requiresDocument: true, cardKinds: ['test'], docTypes: ['TS', 'WP'], ownerships: ['legacy'],
      tab: { key: 'documents', component: {} }, messages: message(null),
    },
  },
  'features/tscRunner/register.ts': { default: { key: 'tscRunner', order: 40, requiresDocument: true, tab: { key: 'documents', component: {} }, messages: message(null) } },
})

/** A file set for fakeTree from a record. */
export const asFileSet = (files: Files): FileSet => files
