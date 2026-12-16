import { describe, expect, it } from 'vitest'
import {
  checkFileKinds,
  checkForbiddenCalls,
  checkImports,
  checkMirror,
  checkNames,
  checkSizes,
  checkSplitLeftovers,
  checkTitles,
  checkTopFolders,
  describeViolations,
} from '@testkit/rules/testTreeRules'
import { realRoots } from '@testkit/rules/sourceFiles'

describe('the real client_gui/tests tree', () => {
  it('has only the allowed folders directly under tests', () => {
    expect(describeViolations(checkTopFolders(realRoots))).toEqual([])
  })

  it('has a source folder of the same path for every folder under the source tops', () => {
    expect(describeViolations(checkMirror(realRoots))).toEqual([])
  })

  it('has only spec files in the spec folders and no spec in testkit and setup', () => {
    expect(describeViolations(checkFileKinds(realRoots))).toEqual([])
  })

  it('has spec file and split folder names of the right form without number tags', () => {
    expect(describeViolations(checkNames(realRoots))).toEqual([])
  })

  it('has no spec left next to the split folder that replaced it', () => {
    expect(describeViolations(checkSplitLeftovers(realRoots))).toEqual([])
  })

  it('keeps every spec within the line and declaration limits', () => {
    expect(describeViolations(checkSizes(realRoots))).toEqual([])
  })

  it('imports only what each place may import', () => {
    expect(describeViolations(checkImports(realRoots))).toEqual([])
  })

  it('uses none of the forbidden calls in specs', () => {
    expect(describeViolations(checkForbiddenCalls(realRoots))).toEqual([])
  })

  it('has English, unique, id-free test titles', () => {
    expect(describeViolations(checkTitles(realRoots))).toEqual([])
  })
})
