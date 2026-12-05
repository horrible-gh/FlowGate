// The Designer Center session this Shell creates and keeps for its own lifetime, with the first-run AI setup its run
// commands wait for.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { createFirstRunAiSetup } from '@/features/ai'
import { documentRead, reviewActivityRead, reviewDocumentRead, reviewRunRead, reviewRunStart, settingsNodeHoldWrite, settingsNodeDiscardWrite } from '@/features/document'
import { useProjectStore } from '@/features/project'
import { createDesignerCenterSession } from '../center/designerCenterSession'
import { createServerFlowGraphSource } from '../center/graph/serverFlowGraphSource'
import { paletteNodeSpec, placedPaletteDefinition, readPaletteDragData } from '@/features/palette/paletteCatalog'

export function useShellCenter() {
  const projectStore = useProjectStore()
  const { t } = useI18n()
  // S1: real Flow Graphs through the project store's Canvas loaders (the sample
  // source stays the session default for tests and previews only).
  // flowgate.v02.0045 S3 (D0004 §2.3 "Palette 연결"): a Palette card dropped on the Canvas becomes a
  // node of the Flow's Graph draft. The Shell is the only part that knows both: it tells the Center
  // session which node a drop means, so the Palette and the Canvas never know each other.
  const aiSetup: ReturnType<typeof createFirstRunAiSetup> = createFirstRunAiSetup({
    context: (): string | null => projectStore.designerSessionOwner && projectId.value && center.state.activeFlowId
      ? `${projectStore.designerSessionOwner}\n${projectId.value}\n${center.state.activeFlowId}` : null,
  })
  const center = createDesignerCenterSession({
    readArchive: (flowId) => projectStore.readFlowArchive(flowId),
    // the first AI setup is applied to the Flow whose command waits for it.
    beforeRunPrepare: (flowId) => aiSetup.request(flowId),
    runSetupCurrent: () => aiSetup.current(),
    // flowgate.v02test.0001 B0001 §2: a v0.1 Flow's 다음 단계 / 전체 실행 are its work documents' existing v0.1 single run.
    v01Run: {
      start: async (flowId, docId, scope) => (await reviewRunStart({ groupId: flowId, docId, scope })).runId,
      // The started run's own final record: /ai-invoke/active drops a run once it ended (no status), so failure is read here.
      readRun: async (runId) => {
        const run = await reviewRunRead(runId)
        return { finished: run.finished, succeeded: run.succeeded }
      },
      readDocument: async (docId) => {
        const read = await reviewDocumentRead(docId)
        return { reviewStatus: read.record.docReviewStatus ?? null, disposed: read.groupDisposed }
      },
      readActivity: async (flowId) => {
        const activity = await reviewActivityRead(flowId)
        return { active: activity.active, status: activity.status }
      },
    },
    // the document read lets auto-layout follow a v0.1 sequence root's supersede chain.
    // the card Hold of the card context menu goes through the card settings.
    source: createServerFlowGraphSource(projectStore, documentRead, { write: settingsNodeHoldWrite },
      { write: async (flowId, nodeKey, on, reason) => (await settingsNodeDiscardWrite(flowId, nodeKey, on, reason)).discarded }),  // F137
    // every placement (click, drag, context menu) passes here, so a default
    // card's label is made in the language of the placing moment, not of the selection.
    readDrop: (transfer) => {
      const definition = readPaletteDragData(transfer)
      return definition ? paletteNodeSpec(placedPaletteDefinition(definition, (key) => t(key))) : null
    },
  })
  // F148-2: the active tab's project; with no tab, the store's active project.
  const projectId = computed<string | null>(() => center.activeProjectId.value ?? projectStore.currentProjectId)

  return { aiSetup, center, projectId }
}
