import { describe, it } from 'vitest'
import { expectDiffPaging } from '@testkit/seed/features/conversation/runChangeDiffPaging'

describe('large stored diff rows', () => {
  it('preserves all del rows through successive pages', async () => {
    await expectDiffPaging('del')
  })
})
