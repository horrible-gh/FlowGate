// Checks of style values and of text written in source files. jsdom lays nothing out, so a CSS value can only be read
// from the file; these helpers find a rule in the text and compare what it says.

/** Finds the text of the rule for a selector, or null when the rule is not there. */
export type RuleFinder = (css: string, selector: string) => string | null

/** From `selector {` to the first closing brace (the selector is part of the answer). */
export const ruleFromSelector: RuleFinder = (css, selector) => {
  const at = css.indexOf(`${selector} {`)
  return at < 0 ? null : css.slice(at, css.indexOf('}', at))
}

/** The text between `{` and the first closing brace of the rule `prefix + selector`. */
export const ruleBodyOf = (prefix: string): RuleFinder => (css, selector) => {
  const head = `${prefix}${selector} {`
  const start = css.indexOf(head)
  return start < 0 ? null : css.slice(start + head.length, css.indexOf('}', start))
}

/** The body of a rule found by a pattern built from the selector (dots, brackets, equals and quotes escaped), spaces collapsed. */
export const ruleByPattern: RuleFinder = (css, selector) => {
  const match = new RegExp(`${selector.replace(/[.[\]="]/g, (char) => `\\${char}`)}\\s*\\{([^}]*)\\}`).exec(css)
  return match ? match[1]!.replace(/\s+/g, ' ') : null
}

/** The body of the rule for a selector that is written as a regular expression source (used as is). */
export const ruleBySource: RuleFinder = (css, selector) => new RegExp(`${selector}\\s*\\{([^}]*)\\}`).exec(css)?.[1] ?? null

/** The text from `marker` to the brace that closes the first block that follows it (an @media block, for one). */
export function blockFrom(source: string, marker: string): string | null {
  const start = source.indexOf(marker)
  if (start < 0) return null
  let depth = 0
  for (let i = source.indexOf('{', start); i >= 0 && i < source.length; i += 1) {
    if (source[i] === '{') depth += 1
    if (source[i] === '}') {
      depth -= 1
      if (depth === 0) return source.slice(start, i + 1)
    }
  }
  return null
}

/** The part of a file after the n-th `<style` (first = 1), or an empty text. */
export const styleAfter = (source: string, marker = '<style', nth = 1): string => source.split(marker)[nth] ?? ''

/** The part of a file from its last `<style>`. */
export const lastStyleBlock = (source: string): string => source.slice(source.lastIndexOf('<style>'))

export type Needle = string | RegExp

const found = (text: string, needle: Needle): boolean => (typeof needle === 'string' ? text.includes(needle) : new RegExp(needle.source, needle.flags.replace(/[gy]/g, '')).test(text))

export interface RuleExpectation {
  selector: string
  has?: readonly Needle[]
  lacks?: readonly Needle[]
}

/** Each named rule must say what `has` lists and nothing `lacks` lists. A missing rule is a violation. */
export function ruleViolations(label: string, css: string, find: RuleFinder, expectations: readonly RuleExpectation[]): string[] {
  const out: string[] = []
  for (const { selector, has = [], lacks = [] } of expectations) {
    const body = find(css, selector)
    if (body === null) {
      out.push(`${label}: no rule for ${selector}`)
      continue
    }
    for (const needle of has) if (!found(body, needle)) out.push(`${label}: ${selector} lacks ${String(needle)}`)
    for (const needle of lacks) if (found(body, needle)) out.push(`${label}: ${selector} has ${String(needle)}`)
  }
  return out
}

export interface TextExpectation {
  has?: readonly Needle[]
  lacks?: readonly Needle[]
  /** How many times a global pattern is found. */
  counts?: readonly { pattern: RegExp; times: number }[]
}

/** The text must hold what `has` lists, hold nothing `lacks` lists and hold each counted pattern exactly `times` times. */
export function textExpectationViolations(label: string, text: string, expectation: TextExpectation): string[] {
  const out: string[] = []
  for (const needle of expectation.has ?? []) if (!found(text, needle)) out.push(`${label}: lacks ${String(needle)}`)
  for (const needle of expectation.lacks ?? []) if (found(text, needle)) out.push(`${label}: has ${String(needle)}`)
  for (const { pattern, times } of expectation.counts ?? []) {
    const actual = (text.match(new RegExp(pattern.source, 'g')) ?? []).length
    if (actual !== times) out.push(`${label}: ${String(pattern)} found ${actual} times, expected ${times}`)
  }
  return out
}

/** The selectors of the rules that set `min-height: 44px` must all match `allowed`; at least one such rule must exist. */
export function tallSelectorViolations(label: string, css: string, allowed: RegExp): string[] {
  const uncommented = css.replace(/\/\*[\s\S]*?\*\//g, '')
  const selectors = [...uncommented.matchAll(/([^{}]*)\{[^}]*min-height: 44px/g)].flatMap((match) => match[1]!.split(/,\n/).map((part) => part.trim()))
  if (selectors.length === 0) return [`${label}: no rule sets min-height: 44px`]
  return selectors.filter((selector) => !allowed.test(selector)).map((selector) => `${label}: ${selector} is 44px high`)
}

/** Every color a style value writes as a hex number or rgb / hsl function. */
export const COLOR_LITERAL = /#[\da-f]{3,8}\b|rgba?\(|hsla?\(/i
