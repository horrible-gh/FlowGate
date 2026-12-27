// The test case API of a Flow: every test case its cards use, once each, and the groups a person puts them in.
// Every name starts with `flowTestCase`. A case's fields have the names and values of the scenario API (testScenario.ts).
//
//   list      GET    /api/v1/flows/{flow_id}/test-cases            -> { groups[{ group_id, name }], cases[row] }
//   one       GET    /api/v1/flows/{flow_id}/test-cases/{key}      -> { case: row, its fields, revision }
//   write     POST   /api/v1/flows/{flow_id}/test-cases            { fields, group_id? } -> { case }
//             PATCH  /api/v1/flows/{flow_id}/test-cases/{key}      { expected_revision, changed fields } -> { case }
//             DELETE /api/v1/flows/{flow_id}/test-cases/{key}
//   card      POST   /api/v1/flows/{flow_id}/nodes/{node_key}/test-cases   { keys } -> { added[case_id], skipped[key] }
//   groups    POST   /api/v1/flows/{flow_id}/test-case-groups              { name } -> { group }
//             PATCH  /api/v1/flows/{flow_id}/test-case-groups/{group_id}   { name } -> { group }
//             DELETE /api/v1/flows/{flow_id}/test-case-groups/{group_id}
//             POST   /api/v1/flows/{flow_id}/test-case-groups/assign       { keys, group_id | null }
//
// A key may change after a write (the list is read again then); an older one keeps naming the same case.
import { deleteRequest, getRequest, patchRequest, postRequest } from '@shared/api'
import { testScenarioCaseBody, toTestScenarioCase, type TestScenarioCase, type TestScenarioCaseFields } from './testScenario'

type Raw = Record<string, unknown>
const enc = encodeURIComponent
const at = (flowId: string) => `/api/v1/flows/${enc(flowId)}`
const record = (value: unknown): Raw => (value && typeof value === 'object' && !Array.isArray(value) ? value as Raw : {})
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : [])
const text = (value: unknown): string => (typeof value === 'string' ? value : typeof value === 'number' ? String(value) : '')

/** A test card that uses a case. */
export interface FlowTestCaseCard { nodeKey: string; cardNo: number | null; cardTitle: string; ended: boolean; caseId: string; caseLabel: string }
export interface FlowTestCaseRow {
  key: string; title: string
  /** null: in no group. */
  groupId: string | null
  checkMethod: 'code' | 'manual'; timeoutSec: number | null
  /** Newest card first. */
  cards: FlowTestCaseCard[]
}
export interface FlowTestCaseGroup { groupId: string; name: string }
export interface FlowTestCaseList { groups: FlowTestCaseGroup[]; cases: FlowTestCaseRow[] }
/** One case with its fields, as the scenario's case windows read a case; `definitionVersion` is its revision. */
export interface FlowTestCaseDetail { row: FlowTestCaseRow; fields: TestScenarioCase }

function toCard(raw: unknown): FlowTestCaseCard {
  const row = record(raw)
  return { nodeKey: text(row.node_key), cardNo: typeof row.card_no === 'number' ? row.card_no : null, cardTitle: text(row.card_title),
    ended: row.ended === true, caseId: text(row.case_id), caseLabel: text(row.case_label) }
}
function toRow(raw: unknown): FlowTestCaseRow {
  const row = record(raw)
  return { key: text(row.key), title: text(row.title), groupId: text(row.group_id) || null, checkMethod: row.check_method === 'code' ? 'code' : 'manual',
    timeoutSec: typeof row.timeout_sec === 'number' ? row.timeout_sec : null, cards: list(row.cards).map(toCard) }
}
function toGroup(raw: unknown): FlowTestCaseGroup {
  const row = record(raw)
  return { groupId: text(row.group_id), name: text(row.name) }
}
function toDetail(raw: unknown): FlowTestCaseDetail {
  const row = record(raw)
  return { row: toRow(row), fields: toTestScenarioCase({ ...row, case_procedure: row.case_procedure ?? row.procedure, definition_version: row.revision }) }
}

export async function flowTestCaseList(flowId: string): Promise<FlowTestCaseList> {
  const data = record((await getRequest<unknown>(`${at(flowId)}/test-cases`)).data)
  return { groups: list(data.groups).map(toGroup), cases: list(data.cases).map(toRow) }
}
export async function flowTestCaseRead(flowId: string, key: string): Promise<FlowTestCaseDetail> {
  return toDetail(record((await getRequest<unknown>(`${at(flowId)}/test-cases/${enc(key)}`)).data).case)
}
export async function flowTestCaseAdd(flowId: string, fields: TestScenarioCaseFields, groupId: string | null): Promise<FlowTestCaseDetail> {
  const body = { ...testScenarioCaseBody(fields), ...(groupId === null ? {} : { group_id: groupId }) }
  return toDetail(record((await postRequest<unknown>(`${at(flowId)}/test-cases`, body)).data).case)
}
/** Only the fields that differ; the revision they were read at guards a concurrent change. */
export async function flowTestCaseChange(flowId: string, key: string, changes: Raw, revision: number): Promise<FlowTestCaseDetail> {
  const response = await patchRequest<unknown>(`${at(flowId)}/test-cases/${enc(key)}`, { ...changes, expected_revision: revision })
  return toDetail(record(response.data).case)
}
export async function flowTestCaseRemove(flowId: string, key: string): Promise<void> {
  await deleteRequest<unknown>(`${at(flowId)}/test-cases/${enc(key)}`)
}
/** Puts the cases in a test card; one the card already has is skipped. */
export async function flowTestCasePut(flowId: string, nodeKey: string, keys: readonly string[]): Promise<void> {
  await postRequest<unknown>(`${at(flowId)}/nodes/${enc(nodeKey)}/test-cases`, { keys })
}
export async function flowTestCaseGroupAdd(flowId: string, name: string): Promise<FlowTestCaseGroup> {
  return toGroup(record((await postRequest<unknown>(`${at(flowId)}/test-case-groups`, { name })).data).group)
}
export async function flowTestCaseGroupRename(flowId: string, groupId: string, name: string): Promise<void> {
  await patchRequest<unknown>(`${at(flowId)}/test-case-groups/${enc(groupId)}`, { name })
}
export async function flowTestCaseGroupRemove(flowId: string, groupId: string): Promise<void> {
  await deleteRequest<unknown>(`${at(flowId)}/test-case-groups/${enc(groupId)}`)
}
export async function flowTestCaseAssign(flowId: string, keys: readonly string[], groupId: string | null): Promise<void> {
  await postRequest<unknown>(`${at(flowId)}/test-case-groups/assign`, { keys, group_id: groupId })
}
