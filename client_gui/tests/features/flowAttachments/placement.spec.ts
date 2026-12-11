import { describe, expect, it } from 'vitest'
import { initialRect } from '@/features/flowAttachments/placement'

describe('first place of an attachment window', () => {
  it('initialRect steps later windows and never goes past the right or bottom edge', () => {
    expect(initialRect(1440, 900, 0)).toEqual({ x: 403, y: 189, width: 720, height: 600 })
    expect(initialRect(1440, 900, 1)).toEqual({ x: 588, y: 249, width: 720, height: 600 })
    for (const [width, height, position] of [[1024, 768, 0], [1024, 768, 3], [800, 500, 0], [600, 400, 2], [1920, 1080, 5]] as const) {
      const rect = initialRect(width, height, position)
      expect(rect.width).toBe(Math.min(720, width - 25))
      expect(rect.height).toBe(Math.min(600, height - 25))
      expect(rect.x + rect.width).toBeLessThanOrEqual(width - 15)
      expect(rect.y + rect.height).toBeLessThanOrEqual(height - 15)
      expect(rect.x).toBeGreaterThanOrEqual(10)
      expect(rect.y).toBeGreaterThanOrEqual(8)
    }
  })
})
