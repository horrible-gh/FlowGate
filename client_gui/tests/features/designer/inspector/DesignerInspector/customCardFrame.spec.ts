import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import type { FlowGraphCardDocument, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import {
  DEFAULT_PALETTE_ITEMS,
  PALETTE_CATEGORIES,
  createCustomPaletteItem,
  paletteItemDefinition,
  paletteNodeSpec,
  type PaletteCategoryKey,
} from '@/features/palette/paletteCatalog'
import { apiFake } from '@testkit/network/apiFake'
import { CARD_SETTINGS_ROUTE, cardLine, mountCardFrame } from '@testkit/seed/features/designer/inspector/cardLineFixtures'
import { reflectionSummaryBody } from '@testkit/seed/features/designer/inspector/features/taskCard/reflectionServer'
import { runCardSettingsRaw } from '@testkit/seed/features/designer/inspector/features/settings/cardSettingsServer'
import { PLACED_FLOW, placedDoc, placedGraph } from '@testkit/seed/features/designer/inspector/placedCards'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

const NAME = 'API 오류 코드 설계'

/** The run card fields of the server (fields.py), nothing stored: the server keeps both cards as run cards. */
const RUN_FIELDS: readonly [string, unknown, readonly unknown[] | null][] = [
  ['instruction', 'use', ['use', 'omit']],
  ['instruction_ai', null, null],
  ['run_ai', null, null],
  ['restart', 0, [-1, 0, 1, 2, 3]],
  ['review_ai', null, null],
  ['review_count', 0, [-1, 0, 1, 2, 3]],
  ['time_limit_sec', 14400, null],
  ['review_basis', 'type', ['type', 'last']],
]

let frames: ProjectEventFrames
let settingsReads: ReturnType<typeof apiFake.on>

beforeEach(() => {
  frames = projectEventFrames()
  answerReadsNotFound()
  apiFake.on(`GET /api/v1/flows/${PLACED_FLOW}/nodes/gn_c/reflections/summary`, apiFake.ok({ ...reflectionSummaryBody(0), flow_id: PLACED_FLOW, node_key: 'gn_c' }))
  // Both cards meet the same server: it keeps a Custom card as a run card.
  const body = { ...runCardSettingsRaw({ run_id: null, graph_revision_no: null, draft_version: 1 }), fields: Object.fromEntries(RUN_FIELDS.map(([name, def, choices]) => [name, { value: def, stored: false, default: def, choices }])) }
  settingsReads = apiFake.on(CARD_SETTINGS_ROUTE, apiFake.ok(body))
  apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({ providers: [{ id: 'aip_opus', name: 'Claude Opus 5' }], execution_policy: { repeat_count_max: 3 } }))
})

/** A card just placed, as the Canvas has it once its save answered (lines, the instruction as its document). */
function placed(key: string, spec: { nodeType: string; docType: string | null; paletteItemId: string; label: string; kind: string }, lines: FlowGraphCardDocument[]): FlowGraphNode {
  const first = lines[0]!
  return {
    id: key,
    kind: spec.kind,
    title: spec.label,
    state: 'draft',
    docType: spec.docType,
    x: 0,
    y: 0,
    structureEditable: true,
    definition: { nodeType: spec.nodeType, docType: spec.docType, paletteItemId: spec.paletteItemId, label: spec.label, assignee: null, rootBound: false },
    document: { docId: first.docId!, typeCode: first.docType, seq: null, title: first.title, docReviewStatus: null, status: 'draft', supersedes: [] },
    cardDocuments: lines,
  }
}

const RESEARCH = placed(
  'gn_n',
  { nodeType: 'document', docType: 'N', paletteItemId: 'research', label: '조사', kind: 'research' },
  [cardLine('instruction', 'N', placedDoc('0007', 'N')), cardLine('report', 'NR', placedDoc('0008', 'NR'))],
)

/** The node a card added to `category` with the Palette [+] becomes when it is dropped (the Designer's drop path). */
function customCard(category: PaletteCategoryKey): FlowGraphNode {
  const made = createCustomPaletteItem({ category, name: NAME, icon: 'api', color: '#ec4899' }, DEFAULT_PALETTE_ITEMS)
  if (!made.ok) throw new Error(made.error)
  const spec = paletteNodeSpec(paletteItemDefinition(made.item, made.item.label))
  return placed('gn_c', spec, [cardLine('instruction', 'T', placedDoc('0013', 'T')), cardLine('report', 'TR', placedDoc('0014', 'TR'))])
}

const tabsOf = (w: VueWrapper) => w.findAll('[data-test="designer-inspector-tabs"] [role="tab"]')

async function openTab(w: VueWrapper, label: string): Promise<void> {
  await tabsOf(w).find((tab) => tab.text().startsWith(label))!.trigger('click')
  await settle()
}

/** What the Inspector shows for a card: its tabs and what each of them holds. */
async function inspect(node: FlowGraphNode) {
  const w = await mountCardFrame(node, placedGraph(node))
  frames.open()
  await settle()
  // A title repeating the card kind is intentionally hidden; a custom name stays visible.
  const titleElement = w.find('[data-test="designer-inspector-title"]')
  const title = titleElement.exists() ? titleElement.text() : null
  const tabs = tabsOf(w).map((tab) => tab.text())
  const rows = w.findAll('[data-test="designer-inspector-body"] [data-test="inspector-slot"]')
  const reflectionRow = w.find('[data-test="inspector-reflection-line"]')
  const reflection = reflectionRow.exists() ? {
    name: reflectionRow.get('[data-test="inspector-slot-name"]').text(),
    empty: reflectionRow.attributes('data-empty'),
    openDisabled: reflectionRow.get('[data-test="inspector-reflection-open"]').attributes('disabled') !== undefined,
    downloadDisabled: reflectionRow.get('[data-test="inspector-reflection-download"]').attributes('disabled') !== undefined,
    editable: reflectionRow.find('[data-test="inspector-slot-edit"]').exists(),
  } : null
  const lines = rows.filter((row) => row.attributes('data-slot') !== 'reflection').map((row) => [
    row.get('[data-test="inspector-slot-name"]').text(),
    row.get('[data-test="inspector-slot-open"]').attributes('title'),
    row.get('[data-test="inspector-slot-edit"]').attributes('title'),
  ])
  await openTab(w, 'Q&A')
  const ask = w.find('[data-test="qna-ask-input"]').exists()
  await openTab(w, '설정')
  const settings = w.findAll('[data-test="inspector-control-row"]').map((row) => row.attributes('data-label'))
  const text = w.text()
  w.unmount()
  return { title, tabs, lines, reflection, ask, settings, text }
}

describe('a Custom card placed from the Palette [+]', () => {
  it.each(PALETTE_CATEGORIES)('added to %s: documents · settings · Q&A as the research card shows them', async (category) => {
    const research = await inspect(RESEARCH)
    const custom = await inspect(customCard(category))
    expect(research.tabs).toEqual(['문서', '설정', 'AI', 'Q&A'])
    expect(research.lines).toEqual([
      ['지시서', '열기', '편집'],
      ['레포트', '열기', '편집'],
    ])
    expect(research.ask).toBe(true)
    // AI and execution controls belong to the AI tab; the settings tab keeps instruction mode.
    expect(research.settings).toEqual(['지시서'])
    expect(research.reflection).toBeNull()
    expect(custom.reflection).toEqual({ name: '반영결과', empty: 'true', openDisabled: true, downloadDisabled: true, editable: false })
    expect({ ...custom, reflection: null, title: null, text: null }).toEqual({ ...research, title: null, text: null })
    // both cards read their own card settings (the server keeps a Custom card as a run card)
    expect(settingsReads.requests.map((request) => request.path)).toEqual(
      expect.arrayContaining([`/api/v1/flows/${PLACED_FLOW}/nodes/gn_n/settings`, `/api/v1/flows/${PLACED_FLOW}/nodes/gn_c/settings`]),
    )
  })

  it('its Inspector title is the name a person gave it; no rule-undecided or gate wording', async () => {
    const custom = await inspect(customCard('control'))
    expect(custom.title).toBe(NAME)
    for (const word of ['사용자 정의 카드', '규칙', '확인 결과', '반려 ▾']) expect(custom.text).not.toContain(word)
  })
})
