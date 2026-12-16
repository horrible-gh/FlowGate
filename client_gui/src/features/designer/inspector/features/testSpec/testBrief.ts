// the test card's Instruction (slot `brief`). Omitted in the card's settings, it has no line and no Canvas button;
// used, it is Empty until it has text. ✎ and the Canvas Instruction button open the same write window.
import { TEST_BRIEF_SLOT, testBriefSettingNoted, testBriefUsed, testBriefWritten } from '../../../center/graph/testCardLines'
import type { InspectorHost } from '../../inspectorHost'
import { inspectorCardNodeKey, inspectorCardWorkReadOnly, type InspectorTarget } from '../../inspectorTarget'
import { cardDocumentContext, openCardLineAction, openDocument } from '../../openDocument'

export interface TestBriefLine { readonly shown: boolean; readonly id: string | null; readonly written: boolean; readonly editable: boolean }

export const TEST_BRIEF_NAME_KEY = 'gui.inspector.testSpec.slot.brief'

/** `omitted`: the card's `instruction` setting as read now; null while it is not read. The setting last read or saved
 * (as the Canvas button reads it) comes first, the server's line last. */
export function testBriefLine(target: InspectorTarget, omitted: boolean | null): TestBriefLine {
  const line = target.cardDocuments.find((item) => item.slot === TEST_BRIEF_SLOT) ?? null
  const nodeKey = inspectorCardNodeKey(target)
  const stored = nodeKey !== null
  const setting = testBriefSettingNoted(target.flowId, nodeKey) ?? omitted
  const used = setting === null ? testBriefUsed(line) : !setting
  return { shown: stored && used, id: line?.docId ?? null, written: used && testBriefWritten(line), editable: stored && used && inspectorCardWorkReadOnly(target) === null }
}

export function openTestBrief(target: InspectorTarget, brief: TestBriefLine): void {
  if (brief.id && brief.written) openDocument(brief.id, 'view', { card: cardDocumentContext(target, brief.id, TEST_BRIEF_SLOT) })
}

export function editTestBrief(target: InspectorTarget, brief: TestBriefLine, name: string, host: InspectorHost | null): void {
  if (!brief.editable) return
  if (brief.id) { openDocument(brief.id, 'edit', { card: cardDocumentContext(target, brief.id, TEST_BRIEF_SLOT) }); return }
  openCardLineAction(target, { name, nameKey: TEST_BRIEF_NAME_KEY, cardSlot: TEST_BRIEF_SLOT }, 'write', host)
}
