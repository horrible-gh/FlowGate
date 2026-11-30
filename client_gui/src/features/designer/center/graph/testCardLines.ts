// F81-9 (0017-T): a test (TS) card has no instruction. Its lines are 시나리오 · 레포트 only, on the Canvas and in the
// Inspector alike. The server may still send an instruction line for the TS document (before the parallel server card
// lands, or on old data): the screen never shows it. The Center imports no Inspector part, so both read this file.

export interface TestCardLineFacts {
  readonly slot: string
  readonly docId: string | null
  readonly docType?: string | null
  readonly hasBody?: boolean
  readonly instructionOmitted?: boolean
}

/** The TS card's 지시서 line (slot `brief`, F81-22); never the old instruction line, which carries the 시나리오. */
export const TEST_BRIEF_SLOT = 'brief'

/** The 지시서 has text: a document whose body is not known empty. Omitted or blank, it shows as 생략. */
export function testBriefWritten(line: TestCardLineFacts | null | undefined): boolean {
  if (!line?.docId || line.hasBody === false) return false
  return line.instructionOmitted !== true || line.hasBody === true
}

const TEST_TYPES = ['TS', 'TSR']
const typeOf = (line: Pick<TestCardLineFacts, 'docType'>) => line.docType?.trim().toUpperCase() ?? ''

/** A test card's lines: a 시나리오 line, or a line carrying a TS / TSR document. */
export function isTestCardLines(lines: readonly TestCardLineFacts[] | null | undefined): boolean {
  return !!lines?.some((line) => line.slot === 'scenario' || TEST_TYPES.includes(typeOf(line)))
}

/**
 * The slot the server keeps the TS document in, for the document API path (`/slots/{slot}/document`) and the document
 * decision only — never a screen name. While an instruction line still carries the TS document the server stores it
 * there (a 시나리오 write is refused 422 slot_shares_a_document); otherwise the 시나리오 line owns it.
 */
export function testScenarioStorageSlot(lines: readonly TestCardLineFacts[] | null | undefined, docId: string | null | undefined): 'instruction' | 'scenario' {
  return !!docId && !!lines?.some((line) => line.slot === 'instruction' && line.docId === docId) ? 'instruction' : 'scenario'
}
