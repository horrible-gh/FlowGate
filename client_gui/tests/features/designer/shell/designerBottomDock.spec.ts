import { describe, expect, it, vi } from 'vitest'
import DesignerBottomDock from '@/features/designer/shell/DesignerBottomDock.vue'
import { mountApp } from '@testkit/mount/mountApp'

const minimap = (flowId: string | null) => ({ flowId, graph: null, viewport: null, canvasSize: null })
const q = (test: string) => document.querySelector<HTMLElement>(`[data-test="${test}"]`)

describe('bottom Dock', () => {
  it('has no Inspector | terminal switch and no terminal place, even with the old bridge provided', async () => {
    const setTarget = vi.fn()
    await mountApp(DesignerBottomDock, {
      props: { height: 300, selectedNode: null, minimap: minimap('p.m.0001') },
      provide: { [Symbol.for('flowgate.designer.bottomDockTerminal')]: { pane: () => 'terminal', select: vi.fn(), setTarget, labels: () => null } },
    })
    expect(q('designer-bottom-switch')).toBeNull()
    expect(q('designer-bottom-terminal')).toBeNull()
    expect(q('designer-bottom-main')).not.toBeNull()
    expect(q('designer-bottom-minimap')).not.toBeNull()
    expect(setTarget).not.toHaveBeenCalled()
  })
})
