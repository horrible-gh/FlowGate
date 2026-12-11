import { describe, expect, it } from 'vitest'
import { splitViolations } from '@testkit/rules/folderRules'
import { appCatalogs, LOCALES, models } from '@testkit/rules/dictionaryRules'
import {
  centerKeyViolations, centerKindViolations, centerTermViolations, designerBlockViolations, inspectorKeyViolations, paletteKeyViolations,
  topKeyViolations,
} from '@testkit/rules/designerDictionary'
import { realRoots } from '@testkit/rules/sourceFiles'

const { srcRoot } = realRoots

// The blocks of the designer part, one per designer area.
const DESIGNER_BLOCKS = ['center', 'file_explorer', 'file_menu', 'inspector', 'nodeTitle', 'palette', 'project_explorer', 'shell', 'top']

// The lines of each known bug. A line that is not listed here is a new violation and stays in the rest of its judgment. The center text and
// the palette items are matched by pattern.
const BLOCK_BUG = ['archive', 'lines'].map((name) => `designer: unexpected: ${name}`)
const CENTER_KEY_BUG = [
  'ai_unavailable_tip_more', 'card_document_brief', 'card_document_brief_blank', 'card_document_empty', 'card_document_scenario', 'card_failure_reasons',
  'card_intervention_causes', 'card_intervention_reasons', 'card_menu', 'card_refusal_reasons', 'command_card', 'discard', 'discarded', 'discarded_icon',
  'document', 'document_storage_unwritable', 'hold', 'hold_icon', 'integration', 'latest_definition_notice', 'open_card_document', 'open_tabs_count',
  'open_tabs_list', 'open_tabs_list_marked', 'past_revision_notice', 'pinned_revision_notice', 'run_lock', 'run_lock_pending', 'tab_archived', 'tab_chat',
  'tab_chat_end', 'tab_conflict', 'tab_run', 'tab_run_end', 'time_machine', 'uncarried',
].map((key) => `designer.center: unexpected: ${key}`)
const CENTER_TERM_BUG = /^(?:ko|ja): .*Flow/
const PALETTE_BUG = /^palette\.items: /
const INSPECTOR_BUG = ['card_id_copied', 'card_id_copy', 'copy_doc_id', 'doc_id_copied'].map((key) => `inspector.header: unexpected: ${key}`)

const paletteLines = async (locale: (typeof LOCALES)[number]): Promise<string[]> => {
  const catalog = await models.paletteCatalog()
  const { PALETTE_ICON_CHOICES } = await models.paletteIcons()
  return paletteKeyViolations((await appCatalogs())[locale], catalog, PALETTE_ICON_CHOICES)
}
const inspectorLines = async (locale: (typeof LOCALES)[number]): Promise<string[]> => {
  const { INSPECTOR_TABS } = await models.inspectorTabs()
  return inspectorKeyViolations((await appCatalogs())[locale], INSPECTOR_TABS)
}
const blockLines = async (locale: (typeof LOCALES)[number]): Promise<string[]> =>
  designerBlockViolations(srcRoot, locale, (await appCatalogs())[locale], DESIGNER_BLOCKS)

describe('designer dictionary blocks', () => {
  for (const locale of LOCALES) {
    it.fails(`product bug: ${locale} designer dictionary holds the blocks archive and lines beyond the list`, async () => {
      expect(splitViolations(await blockLines(locale), BLOCK_BUG).known).toEqual([])
    })

    it(`keeps one top-level designer block in the ${locale} dictionary file`, async () => {
      expect(splitViolations(await blockLines(locale), BLOCK_BUG).rest).toEqual([])
    })
  }

  it.each(LOCALES)('%s center node kinds and states match the node kind model', async (locale) => {
    const { FLOW_NODE_KINDS, FLOW_NODE_STATES } = await models.nodeKinds()
    expect(centerKindViolations((await appCatalogs())[locale], FLOW_NODE_KINDS, FLOW_NODE_STATES)).toEqual([])
  })

  for (const locale of LOCALES) {
    it.fails(`product bug: ${locale} center block holds thirty-six keys beyond the list`, async () => {
      expect(splitViolations(centerKeyViolations((await appCatalogs())[locale]), CENTER_KEY_BUG).known).toEqual([])
    })

    it(`keeps the ${locale} center block free of the removed keys and the edge and shell keys that were dropped`, async () => {
      expect(splitViolations(centerKeyViolations((await appCatalogs())[locale]), CENTER_KEY_BUG).rest).toEqual([])
    })
  }

  it.fails('product bug: Korean and Japanese center texts still write Flow in three texts', async () => {
    const catalogs = await appCatalogs()
    expect(splitViolations(centerTermViolations(catalogs.ko, catalogs.ja), CENTER_TERM_BUG).known).toEqual([])
  })

  it('writes the flow term in the tab label and in the other center texts as the language dictates', async () => {
    const catalogs = await appCatalogs()
    expect(splitViolations(centerTermViolations(catalogs.ko, catalogs.ja), CENTER_TERM_BUG).rest).toEqual([])
  })

  for (const locale of LOCALES) {
    it.fails(`product bug: ${locale} palette items hold the key plan that the palette model does not list`, async () => {
      expect(splitViolations(await paletteLines(locale), PALETTE_BUG).known).toEqual([])
    })

    it(`covers the categories, icons and colors of the palette model in the ${locale} dictionary`, async () => {
      expect(splitViolations(await paletteLines(locale), PALETTE_BUG).rest).toEqual([])
    })
  }

  for (const locale of LOCALES) {
    it.fails(`product bug: ${locale} inspector header holds four copy keys beyond the list`, async () => {
      expect(splitViolations(await inspectorLines(locale), INSPECTOR_BUG).known).toEqual([])
    })

    it(`keeps every other inspector block of the ${locale} dictionary to the keys the frame reads`, async () => {
      expect(splitViolations(await inspectorLines(locale), INSPECTOR_BUG).rest).toEqual([])
    })
  }

  it.each(LOCALES)('%s top keys cover every scope, example, density and menu item', async (locale) => {
    expect(topKeyViolations((await appCatalogs())[locale], await models.designerTop())).toEqual([])
  })
})
