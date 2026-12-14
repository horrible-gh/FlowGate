import { describe, expect, it } from 'vitest'
import { SORT_STORAGE_KEY, countByOrigin, rangeKeys, readSort, sortFiles } from '@/features/flowAttachments/listView'
import { datedFiles } from '@testkit/seed/features/flowAttachments/windowFiles'

describe('list view helpers of the attachment window', () => {
  it('sortFiles keeps the incoming order on equal times', () => {
    const [first] = datedFiles()
    const same = [{ ...first!, key: 'x' }, { ...first!, key: 'y' }, { ...first!, key: 'z' }]
    expect(sortFiles(same, 'newest').map((file) => file.key)).toEqual(['x', 'y', 'z'])
    expect(sortFiles(same, 'oldest').map((file) => file.key)).toEqual(['x', 'y', 'z'])
  })

  it('countByOrigin and rangeKeys', () => {
    expect(countByOrigin(datedFiles())).toEqual({ all: 6, ai: 2, upload: 3, test_evidence: 0 })
    expect(rangeKeys(['a', 'b', 'c', 'd'], 'c', 'a')).toEqual(['a', 'b', 'c'])
    expect(rangeKeys(['a', 'b'], 'gone', 'a')).toBeNull()
    expect(rangeKeys(['a', 'b'], null, 'a')).toBeNull()
  })

  it('readSort ignores a broken stored value', () => {
    localStorage.setItem(SORT_STORAGE_KEY, 'sideways')
    expect(readSort()).toBe('newest')
  })
})
