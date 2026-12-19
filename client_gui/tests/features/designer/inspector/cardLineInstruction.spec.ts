import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import {
  CARD_SETTINGS_ROUTE,
  cardSettingsBody,
  mountCardFrame,
  reselectCard,
  serveCardLinesOnly,
  settingsReads,
} from '@testkit/seed/features/designer/inspector/cardLineFixtures'
import { PLACED_CARDS, PLACED_FLOW, placedCard, placedGraph } from '@testkit/seed/features/designer/inspector/placedCards'
import { settle } from '@testkit/time/settle'

beforeEach(() => {
  serveCardLinesOnly()
})

const names = (w: VueWrapper) => w.findAll('[data-test="designer-inspector-body"] [data-test="inspector-slot"]').map((row) => row.get('[data-test="inspector-slot-name"]').text())
const settingsPath = (nodeId: string) => `/api/v1/flows/${PLACED_FLOW}/nodes/${nodeId}/settings`

// A current test card keeps its brief in the `brief` slot, not an `instruction` line (see placedCardLines.spec.ts).
const CARDS_WITH_INSTRUCTION = PLACED_CARDS.filter((entry) => entry.node.docType !== 'TS' && entry.node.cardDocuments!.some((own) => own.slot === 'instruction'))

describe('the instruction line follows the card settings', () => {
  // Every card with an instruction line, whatever its name (design cards call it the design instruction).
  it.each(CARDS_WITH_INSTRUCTION)('$card: leaves the instruction line out when the settings omit it', async ({ node, names: expected, section }) => {
    apiFake.on(CARD_SETTINGS_ROUTE, apiFake.ok(cardSettingsBody('omit')))
    const w = await mountCardFrame(node, placedGraph(node))
    expect(settingsReads().map((request) => request.path)).toContain(settingsPath(node.id))
    // Reflection is a separate result line, not an instruction, so omission must leave it visible.
    expect(names(w)).toEqual(section === 'taskCard' ? [...expected.slice(1), '반영결과'] : expected.slice(1))
  })

  it('keeps the instruction line when it is used, when the read failed, and on a card not saved yet', async () => {
    const task = placedCard('task').node
    let w = await mountCardFrame(task, placedGraph(task))
    expect(names(w)).toEqual(['지시서', '레포트', '반영결과'])
    w.unmount()
    apiFake.on(CARD_SETTINGS_ROUTE, serverError('offline'))
    w = await mountCardFrame(task, placedGraph(task))
    expect(names(w)).toEqual(['지시서', '레포트', '반영결과'])
    w.unmount()
    const before = settingsReads().length
    apiFake.on(CARD_SETTINGS_ROUTE, apiFake.ok(cardSettingsBody('omit')))
    const unsaved = { ...task, id: 'tmp_abc' }
    w = await mountCardFrame(unsaved, placedGraph(unsaved))
    expect(names(w)).toEqual(['지시서', '레포트'])
    expect(settingsReads()).toHaveLength(before)
  })

  it('reads no card settings for the lines of a requirement or a work plan card', async () => {
    const requirement = placedCard('requirement').node
    const first = await mountCardFrame(requirement, placedGraph(requirement))
    expect(names(first)).toEqual(['요구사항'])
    first.unmount()
    const plan = placedCard('work plan').node
    const second = await mountCardFrame(plan, placedGraph(plan))
    expect(names(second)).toEqual(['작업계획'])
    expect(settingsReads()).toEqual([])
  })

  it('follows the settings of another selected card and drops a late answer of the previous card', async () => {
    const held = apiFake.hold()
    apiFake.on(CARD_SETTINGS_ROUTE, held.reply, apiFake.ok(cardSettingsBody('use')))
    const task = placedCard('task').node
    const research = placedCard('research').node
    const w = await mountCardFrame(task, placedGraph(task))
    await reselectCard(w, research, placedGraph(research))
    held.release(apiFake.ok(cardSettingsBody('omit')))
    await settle()
    expect(names(w)).toEqual(['지시서', '레포트'])
  })
})
