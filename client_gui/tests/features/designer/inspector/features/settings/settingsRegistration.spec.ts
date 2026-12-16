import { describe, expect, it } from 'vitest'
import settingsRegistration from '@/features/designer/inspector/features/settings/register'
import { inspectorRegistry, registrationApplies, registrationViolations } from '@/features/designer/inspector/inspectorRegistry'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { SELECTIONS, probePart, registration, registrationModules, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

const PART = probePart('part')
const SLOT = targetOf(SELECTIONS.sequenceNoDocument).slot!
const v01 = targetOf(SELECTIONS.sequence)
const freeDoc = (docType: string, cardKind: InspectorTarget['cardKind']): InspectorTarget => ({
  ...v01,
  nodeId: `doc:free-${docType}`,
  docId: `flowgate.v02.0060.0099-${docType}`,
  docType,
  cardKind,
  slot: null,
})

describe('requiresSlot (registry condition)', () => {
  // The settings tab follows the Node's settings kind (a Graph card has its own settings, a v0.1 Node keeps them as a
  // sequence step); the slot rule stays inside that.
  it('the settings registration declares settings kinds instead', () => {
    expect(settingsRegistration.requiresSlot).toBeUndefined()
    // and the Graph work plan card (plan).
    expect(settingsRegistration.settingsKinds).toEqual(['run', 'test', 'plan'])
    expect(inspectorRegistry.entries.find((entry) => entry.key === 'settings')?.settingsKinds).toEqual(['run', 'test', 'plan'])
  })

  it('a registration with requiresSlot applies only to a target with a slot', () => {
    const entry = registration({ key: 'a', order: 1, requiresDocument: false, requiresSlot: true, headerMeta: PART })
    expect(registrationApplies(entry, { ...v01, slot: SLOT })).toBe(true)
    expect(registrationApplies(entry, { ...v01, slot: null })).toBe(false)
  })

  it('absent or false changes nothing (other registrations keep applying to slot-less Nodes)', () => {
    for (const requiresSlot of [undefined, false]) {
      const entry = registration({ key: 'a', order: 1, requiresDocument: false, requiresSlot, headerMeta: PART })
      expect(registrationApplies(entry, { ...v01, slot: null })).toBe(true)
    }
  })

  it('a non-boolean value is a contract violation naming the folder', () => {
    const modules = registrationModules([registration({ key: 'a', order: 1, headerMeta: PART, requiresSlot: 'yes' as never })])
    expect(registrationViolations(modules)).toEqual(['features/a: requiresSlot is not a boolean'])
  })
})

describe('the settings tab on a sequence Flow', () => {
  it.each([
    ['N', 'research'],
    ['NR', 'research'],
    ['T', 'task'],
    ['TR', 'task'],
    ['D', 'design'],
    ['DS', 'design'],
    ['TS', 'test'],
    ['V', 'test'],
  ] as const)('a free %s document (no slot) gets no settings tab', (docType, cardKind) => {
    expect(registrationApplies(settingsRegistration, freeDoc(docType, cardKind))).toBe(false)
  })

  it('a step Node keeps it: with a document (started) and without one (not started)', () => {
    expect(registrationApplies(settingsRegistration, { ...v01, slot: SLOT })).toBe(true)
    expect(registrationApplies(settingsRegistration, targetOf(SELECTIONS.sequenceNoDocument))).toBe(true)
  })
})
