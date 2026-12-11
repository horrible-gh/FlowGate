import { describe, expect, it } from 'vitest'
import { idle, graph } from '@testkit/seed/features/designer/center/runControlFixture'
import { mountApp } from '@testkit/mount/mountApp'
import RevisionNotice from '@/features/designer/center/RevisionNotice.vue'
import { isNonLatestRevision } from '@/features/designer/center/graph/revisionView'
import { editableRevision } from '@/features/designer/center/edit/draftModel'
import { nodeTitleEdit } from '@/features/designer/center/graph/nodeTitle'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'

const past = (extra: Partial<FlowGraph> = {}): FlowGraph => ({
  ...graph(), viewMode: 'revision', viewRevisionNo: 1, latestRevisionNo: 2, draft: null, ...extra,
})

describe('non-latest revision notice and shared edit lock', () => {
  it.each(['ko', 'en', 'ja'] as const)('shows a pinned revision and the editing limit in %s', async (locale) => {
    const { wrapper } = await mountApp(RevisionNotice, { props: { graph: past() }, locale })
    const text = wrapper.get('[role="status"]').text()
    expect(text).toContain('1')
    expect(text).toContain('2')
    expect(text).not.toContain('gui.designer')
    expect(text).toMatch(/편집|Editing|編集/)
  })

  it('uses neutral wording for a history view not pinned by the current run', async () => {
    const { wrapper } = await mountApp(RevisionNotice, { props: { graph: past({ run: { ...idle, revisionNo: 2 } }) }, locale: 'en' })
    expect(wrapper.text()).toContain('Showing revision 1')
    expect(wrapper.text()).not.toContain('run-pinned')
  })

  it.each([
    { viewMode: 'draft' }, { viewRevisionNo: null }, { latestRevisionNo: null },
  ])('does not show a notice for %j', async (extra) => {
    const current = past(extra)
    expect(isNonLatestRevision(current)).toBe(false)
    const { wrapper } = await mountApp(RevisionNotice, { props: { graph: current } })
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
  })

  it.each(['ko', 'en', 'ja'] as const)('explains latest editing with the original run revision in %s', async (locale) => {
    const latest = past({ viewRevisionNo: 2 })
    const { wrapper } = await mountApp(RevisionNotice, { props: { graph: latest }, locale })
    expect(wrapper.get('[role="status"]').text()).toContain('1')
    expect(wrapper.text()).toContain('2')
    expect(wrapper.text()).not.toContain('gui.designer')
    expect(editableRevision(latest)?.run?.revisionNo).toBe(1)
  })

  it('keeps structure and title editing locked for a past revision', () => {
    const current = past()
    expect(editableRevision(current)).toBeNull()
    const card = { ...current.nodes[0], titleState: { title: 'Title', version: 1 } } as typeof current.nodes[number]
    expect(nodeTitleEdit(current, card).editable).toBe(false)
    expect(editableRevision(past({ viewRevisionNo: 2 }))).not.toBeNull()
  })
})
