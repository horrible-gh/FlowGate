// F81-9 (0017-T): a test (TS) card has no instruction. Its lines are Scenario · Report only, on the Canvas and in the
// Inspector alike. The server may still send an instruction line for the TS document (before the parallel server card
// lands, or on old data): the screen never shows it. The Center imports no Inspector part, so both read this file.
import { shallowReactive } from 'vue'

export interface TestCardLineFacts {
  readonly slot: string
  readonly docId: string | null
  readonly docType?: string | null
  readonly hasBody?: boolean
  readonly instructionOmitted?: boolean
}

/** The TS card's Instruction line (slot `brief`, F81-22); never the old instruction line, which carries the Scenario. */
export const TEST_BRIEF_SLOT = 'brief'

/** The card's settings use the Instruction: the server's brief line says it is not omitted (no line: omitted). */
export function testBriefUsed(line: TestCardLineFacts | null | undefined): boolean {
  return !!line && line.instructionOmitted === false
}

/** F81-30: each card's `instruction` setting (omitted or not) as the Inspector last read or saved it, by flow and node
 * key. The Inspector line, its window and the Canvas button read it before the server's brief line. */
const briefSettings = shallowReactive(new Map<string, boolean>())
const briefSettingKey = (flowId: string, nodeKey: string) => `${flowId}\n${nodeKey}`
export function noteTestBriefSetting(flowId: string, nodeKey: string, omitted: boolean): void {
  if (briefSettings.get(briefSettingKey(flowId, nodeKey)) !== omitted) briefSettings.set(briefSettingKey(flowId, nodeKey), omitted)
}
export function testBriefSettingNoted(flowId: string | null | undefined, nodeKey: string | null | undefined): boolean | null {
  return flowId && nodeKey ? briefSettings.get(briefSettingKey(flowId, nodeKey)) ?? null : null
}

/** The Instruction has text: a document whose body is not known empty. */
export function testBriefWritten(line: TestCardLineFacts | null | undefined): boolean {
  if (!line?.docId || line.hasBody === false) return false
  return line.instructionOmitted !== true || line.hasBody === true
}

const TEST_TYPES = ['TS', 'TSR']
const typeOf = (line: Pick<TestCardLineFacts, 'docType'>) => line.docType?.trim().toUpperCase() ?? ''

/** A test card's lines: a Scenario line, or a line carrying a TS / TSR document. */
export function isTestCardLines(lines: readonly TestCardLineFacts[] | null | undefined): boolean {
  return !!lines?.some((line) => line.slot === 'scenario' || TEST_TYPES.includes(typeOf(line)))
}

/**
 * The slot the server keeps the TS document in, for the document API path (`/slots/{slot}/document`) and the document
 * decision only — never a screen name. While an instruction line still carries the TS document the server stores it
 * there (a Scenario write is refused 422 slot_shares_a_document); otherwise the Scenario line owns it.
 */
export function testScenarioStorageSlot(lines: readonly TestCardLineFacts[] | null | undefined, docId: string | null | undefined): 'instruction' | 'scenario' {
  return !!docId && !!lines?.some((line) => line.slot === 'instruction' && line.docId === docId) ? 'instruction' : 'scenario'
}
