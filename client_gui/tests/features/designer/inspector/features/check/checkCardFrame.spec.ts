import { describe, expect, it } from 'vitest'
import { createInspectorRegistry, inspectorRegistry } from '@/features/designer/inspector/inspectorRegistry'
import { httpError } from '@testkit/network/httpErrors'
import { tabLabels } from '@testkit/seed/features/designer/inspector/frameFixtures'
import { SELECTIONS, registrationModules } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { AC_DOC, AC_NODE, acSelection, checkServer } from '@testkit/seed/features/designer/inspector/features/check/checkServer'
import { click, el, mountCheckFrame } from '@testkit/seed/features/designer/inspector/features/check/checkScreen'

describe('check card in the Frame (real registry)', () => {
  it('the registration: key check, order 430, AC cards with a document, documents tab and header action', () => {
    const entry = inspectorRegistry.entries.find((candidate) => candidate.key === 'check')!
    expect(entry).toMatchObject({ key: 'check', order: 430, cardKinds: ['check'], requiresDocument: true })
    expect(entry.tab?.key).toBe('documents')
    expect(entry.headerAction).toBeDefined()
    expect(entry.docTypes).toBeUndefined()
  })

  it.each(['v01', 'graph', 'unassigned'] as const)('AC in a %s Flow: the section leads the documents tab alone, the final approval in the header', async (ownership) => {
    checkServer()
    const { wrapper: w } = await mountCheckFrame(acSelection({ ownership, viewMode: ownership === 'v01' ? null : 'draft' }))
    expect(el(w, 'inspector-check').exists()).toBe(true)
    // The common documents list is not repeated beneath the card.
    expect(w.find('[data-test="inspector-documents"]').exists()).toBe(false)
    const actions = w.get('[data-test="designer-inspector-actions"]')
    expect(actions.find('[data-test="check-approve"]').text()).toBe('최종 확인')
    // The review header actions are not on an AC.
    expect(actions.find('[data-test="inspector-actions"]').exists()).toBe(false)
  })

  it("the section's Git panel button leaves the Frame as the Host intent show-tool: git", async () => {
    checkServer()
    const { wrapper: w } = await mountCheckFrame(acSelection())
    await click(w, 'check-open-git')
    expect(w.emitted('host')).toEqual([[{ kind: 'show-tool', tool: 'git' }]])
  })

  it.each([
    ['sequence task', SELECTIONS.sequence],
    ['sequence slot without a document', SELECTIONS.sequenceNoDocument],
    ['graph test', SELECTIONS.graph],
    ['graph gate (no Graph gate confirm here)', SELECTIONS.graphGate],
    ['unassigned requirement', SELECTIONS.unassigned],
  ])('%s: no check section, no final approval, no Git read', async (_label, selection) => {
    const server = checkServer()
    const { wrapper: w } = await mountCheckFrame(selection)
    expect(el(w, 'inspector-check').exists()).toBe(false)
    expect(el(w, 'inspector-check-action').exists()).toBe(false)
    expect(server.gitReads()).toHaveLength(0)
    expect(server.documentReads(AC_DOC)).toHaveLength(0)
  })

  it('an AC Node without its document: header only', async () => {
    const server = checkServer()
    const { wrapper: w } = await mountCheckFrame(acSelection({}, { ...AC_NODE, document: null }))
    expect(el(w, 'inspector-check').exists()).toBe(false)
    expect(server.gitReads()).toHaveLength(0)
  })

  it('without the check registration the AC tab row is the same (the section adds no tab)', async () => {
    checkServer()
    const { wrapper: w } = await mountCheckFrame(acSelection())
    const withCheck = tabLabels(w)
    w.unmount()
    const modules = registrationModules(inspectorRegistry.entries.filter((entry) => entry.key !== 'check'))
    const { wrapper: w2 } = await mountCheckFrame(acSelection(), createInspectorRegistry(modules))
    expect(tabLabels(w2)).toEqual(withCheck)
    expect(el(w2, 'inspector-check').exists()).toBe(false)
  })

  it('a failed Git read leaves the header as it is', async () => {
    // Both check parts (section and header action) read the Git state; both fail.
    const server = checkServer()
    server.failGitRead(httpError(500, {}), Infinity)
    const { wrapper: w } = await mountCheckFrame(acSelection())
    expect(el(w, 'check-git-error').exists()).toBe(true)
    expect(w.find('[data-test="inspector-documents"]').exists()).toBe(false)
    expect(w.get('[data-test="designer-inspector-header"]').text()).toContain('Final Approval')
  })

  it.each(['pending_review', 'approved'])('AC with status %s shows no undecided button or wording', async (status) => {
    const server = checkServer()
    server.acs.get(AC_DOC)!.status = status
    const { wrapper: w } = await mountCheckFrame(acSelection({}, { ...AC_NODE, document: { ...AC_NODE.document!, docReviewStatus: status } }))
    const text = w.text()
    // The undecided wording stays out of the check card; the header memo works on every card with a document.
    for (const word of ['게이트', 'gate', '위임', '전개', 'AI 전달', '재시도', '마지막 확인', '연동 전']) expect(text).not.toContain(word)
    expect(w.get('[data-test="designer-inspector-memo"]').attributes('disabled')).toBeUndefined()
  })
})
