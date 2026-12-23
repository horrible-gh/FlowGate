import { describe, expect, it } from 'vitest'
import { applyCommands } from '@/features/designer/center/edit/graphEditCommands'
import { joinAmbiguous, planCardRemoval } from '@/features/designer/center/edit/cardRemoval'
import { draftModel } from '@testkit/seed/features/designer/center/edit/draftFixtures'

type Pair = [string, string]

/** The cards and arrows left after `keys` are deleted from the cards the arrows name, `discarded` ones among them. */
function after(edges: Pair[], keys: string[], discarded: string[]) {
  const model = draftModel([...new Set(edges.flat())], edges)
  let n = 0
  const plan = planCardRemoval(model, keys, (key) => discarded.includes(key), () => `tmp_${++n}`)
  const left = applyCommands(model, plan.commands)!
  return { removed: plan.removed, arrows: left.edges.map((edge) => `${edge.source}>${edge.target}`) }
}

describe('deleting cards of the draft', () => {
  it('joins the card before a discarded card to the card after it with a new arrow', () => {
    expect(after([['a', 'b'], ['b', 'c']], ['b'], ['b'])).toEqual({ removed: ['b'], arrows: ['a>c'] })
  })

  it('takes the arrows of a card that is not discarded along', () => {
    expect(after([['a', 'b'], ['b', 'c']], ['b'], [])).toEqual({ removed: ['b'], arrows: [] })
  })

  it('joins one card to several and several to one', () => {
    expect(after([['a', 'b'], ['b', 'c'], ['b', 'd']], ['b'], ['b']).arrows).toEqual(['a>c', 'a>d'])
    expect(after([['a', 'b'], ['x', 'b'], ['b', 'c']], ['b'], ['b']).arrows).toEqual(['a>c', 'x>c'])
  })

  it('only removes a discarded card at an end', () => {
    expect(after([['a', 'b']], ['b'], ['b'])).toEqual({ removed: ['b'], arrows: [] })
  })

  it('adds no arrow where the next card still follows another way, unless that way runs through a discarded card', () => {
    const square: Pair[] = [['a', 'b'], ['b', 'c'], ['a', 'd'], ['d', 'c']]
    expect(after(square, ['b'], ['b']).arrows).toEqual(['a>d', 'd>c'])
    expect(after(square, ['b'], ['b', 'd']).arrows).toEqual(['a>d', 'd>c', 'a>c'])
  })

  it('joins over discarded cards in a row deleted together', () => {
    expect(after([['a', 'b'], ['b', 'c'], ['c', 'd']], ['b', 'c'], ['b', 'c'])).toEqual({ removed: ['b', 'c'], arrows: ['a>d'] })
  })

  it('keeps a discarded card with several cards on both sides, until one side is down to one', () => {
    const cross: Pair[] = [['a', 'b'], ['x', 'b'], ['b', 'c'], ['b', 'd']]
    expect(after(cross, ['b'], ['b'])).toEqual({ removed: [], arrows: ['a>b', 'x>b', 'b>c', 'b>d'] })
    expect(after(cross, ['b', 'x'], ['b'])).toEqual({ removed: ['x', 'b'], arrows: ['a>c', 'a>d'] })
  })

  it('counts cards, not arrows, on each side', () => {
    const links = (pairs: Pair[]) => pairs.map(([source, target]) => ({ source, target }))
    expect(joinAmbiguous(links([['a', 'b'], ['x', 'b'], ['b', 'c'], ['b', 'd']]), 'b')).toBe(true)
    expect(joinAmbiguous(links([['a', 'b'], ['a', 'b'], ['b', 'c'], ['b', 'd']]), 'b')).toBe(false)
  })
})
