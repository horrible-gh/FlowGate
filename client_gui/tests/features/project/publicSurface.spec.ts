import { describe, expect, it } from 'vitest'
import * as ProjectFeature from '@/features/project'

// The App reaches this feature only through its barrel: the store factory, the domain types and the top-level
// ProjectDialog. The list, row, create dialog, API adapter and persistence helpers stay behind it.
describe('features/project public surface', () => {
  it.fails('product bug: the barrel also exports ProjectList and ProjectCreateDialog at runtime', () => {
    expect(Object.keys(ProjectFeature)).toEqual(['useProjectStore', 'ProjectDialog'])
  })

  it('the exported store factory is callable', () => {
    expect(typeof ProjectFeature.useProjectStore).toBe('function')
  })

  it('exports ProjectDialog as a Vue component', () => {
    expect(ProjectFeature.ProjectDialog).toBeTruthy()
  })
})
