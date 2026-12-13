/**
 * Short document labels inside a named card; persisted types and step keys stay unchanged.
 * a design sheet is 「설계 지시」 (DS) or 「설계서」 (D / P / L / DB), the two
 * names the Designer's Design card gives its lines — never one 「Design document」.
 */
export function workPlanDocumentNameKey(type: string, pairRole: string): string {
  if (type === 'TS') return 'document.scenario'
  if (type === 'TSR') return 'document.test_report'
  if (type === 'DS') return 'document.design_instruction'
  if (['D', 'P', 'L', 'DB'].includes(type)) return 'document.design'
  if (pairRole === 'instruction') return 'document.instruction'
  if (pairRole === 'result') return 'document.report'
  return 'document.design'
}
