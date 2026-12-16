import { describe, expect, it } from 'vitest'
import InspectorLockNote from '@/features/designer/inspector/parts/InspectorLockNote.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('InspectorLockNote', () => {
  it('says that it is running by default and shows the caller text when given', async () => {
    const { wrapper: common } = await mountApp(InspectorLockNote)
    expect(common.text()).toBe('🔒 실행 중')
    const { wrapper: own } = await mountApp(InspectorLockNote, { props: { text: '위임 진행 중' } })
    expect(own.text()).toBe('🔒 위임 진행 중')
  })
})
