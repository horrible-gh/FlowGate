/**
 * The Group rename's own refusals (module_routes.patch_module / module_identifiers) say what is wrong; any other
 * refusal keeps the general sentence of its reason.
 */
export const GROUP_REFUSAL_TEXT: Readonly<Record<string, string>> = {
  module_identifier_taken: 'rename.server.taken',
  module_identifier_reserved: 'rename.server.reserved',
  module_rename_busy: 'rename.server.busy',
  module_rename_branch_exists: 'rename.server.branchExists',
  module_rename_path_exists: 'rename.server.pathExists',
  module_rename_git_failed: 'rename.server.gitFailed',
  module_identifier_required: 'rename.identProblem.empty',
  module_identifier_uppercase: 'rename.identProblem.upper',
  module_identifier_invalid: 'rename.identProblem.chars',
  module_identifier_too_long: 'rename.identProblem.long',
  module_title_required: 'rename.required',
  module_title_too_long: 'rename.nameLong',
  module_not_found: 'rename.server.notFound',
}
/** v02gui.0027: the Group archive's own refusals (module_routes archive_module). */
export const GROUP_ARCHIVE_REFUSAL_TEXT: Readonly<Record<string, string>> = {
  already_archived: 'archive.server.already',
  module_not_found: 'rename.server.notFound',
}
/** v02gui.0027 (0008-T): the Group delete's refusals (module_routes delete_module) and those of its Archive instead. */
export const GROUP_DELETE_REFUSAL_TEXT: Readonly<Record<string, string>> = {
  ...GROUP_ARCHIVE_REFUSAL_TEXT,
}
