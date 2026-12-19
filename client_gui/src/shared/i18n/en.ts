import { PRODUCT_NAME } from '../productName'

export default {
  common: {
    reset: 'Revert',
    toast: {
      ai_provider_in_use: "This AI cannot be deleted while a task is using it.",
    },
  },
  auth: {
    login: {
      title: `${PRODUCT_NAME} Sign In`,
      password: 'Password',
      show_password: 'Show password',
      hide_password: 'Hide password',
      username_or_email: 'Username or email',
      username_or_email_placeholder: 'Enter username or email',
      password_placeholder: 'Enter password',
      os_login: 'OS sign in',
      os_mode: 'Signing in with an OS account',
      os_mode_hint: 'Enter the OS account name and password of the server computer.',
      os_username: 'OS account name',
      os_username_placeholder: 'e.g. DOMAIN\\user or user',
      os_submit: 'Sign in with OS account',
      os_back: `Sign in with a ${PRODUCT_NAME} account`,
      os_unavailable: 'OS sign-in is not available on this server.',
      contact_admin: 'Contact your administrator.',
      admin_setup_failed: 'Administrator setup failed — check the server log.',
      required: 'Enter a username and password.',
      submit: 'Sign in',
      forgot_password: 'Forgot your password?',
      redirecting: 'Redirecting...',
      locked: {
        title: 'Account locked',
        message: 'Your account has been temporarily locked after more than five failed login attempts.',
        countdown: 'Unlocked in: {time}',
      },
      error: {
        invalid_credentials: 'The username or password is incorrect.',
        attempt_count: 'Login attempt {count}/5',
        attempt_count_warning: 'One more failed attempt will lock the account for 15 minutes.',
        os_login_unavailable: 'OS sign-in is not available on this server right now. Contact your administrator.',
        account_inactive: 'This account is turned off. Contact your administrator.',
      },
    },
    totp: {
      title: 'Two-factor authentication (OTP)',
      instruction: 'Enter the 6-digit code from your authenticator app.',
      code_label: 'Authentication code',
      submit: 'Verify',
      use_backup: 'Use backup code',
      back: 'Back',
      lost_hint: 'If you lost your authenticator app, ask your administrator to reset TOTP.',
      error: {
        invalid_code: 'The authentication code is invalid.',
        code_expired: 'Your session has expired. Please sign in again.',
      },
      backup: {
        title: 'Enter backup code',
        instruction: 'Enter one backup code issued during enrollment. Each code can be used only once.',
        code_label: 'Backup code',
        submit: 'Verify',
        back_to_otp: 'Back to OTP entry',
        error: {
          invalid: 'The backup code is invalid.',
          used: 'This backup code has already been used.',
        },
      },
    },
    totp_setup: {
      title: 'Set up two-step verification',
      instruction: 'Your administrator requires two-step verification before you can sign in.',
      start: 'Start setup',
      secret_label: 'Key for your authenticator app',
      uri_label: 'Open in authenticator app (otpauth)',
      backup_title: 'Backup codes — shown only this once',
      code_label: '6-digit code from the app',
      submit: 'Finish setup',
      pending_hint: 'Setup is finished only when the code is confirmed. If you leave before that, nothing is saved and signing in again starts over with a new key.',
      failed: 'Two-step verification could not be set up.',
    },
    invite: {
      title: 'Accept invitation',
      instruction: 'Set a password for {username} ({email}).',
      submit: 'Set password',
      back: 'Back to sign in',
      invalid: 'This invitation link is invalid or has expired. Ask your administrator for a new one.',
      accepted: 'Your password is set. Please sign in.',
    },
    password: {
      change: {
        title: 'Password change required',
        initial_message: 'This is your first login. Please set a secure new password.',
        expired_message: 'Your password has expired. Please set a new password.',
      },
      current_label: 'Current password',
      new_label: 'New password',
      confirm_label: 'Confirm password',
      policy_hint: 'At least 12 characters and any two of uppercase, lowercase, number, or special character',
      submit: 'Change password',
      error: {
        policy_violation: 'The password does not satisfy the policy. {policy}',
        mismatch: 'The new passwords do not match.',
        current_incorrect: 'The current password is incorrect.',
      },
    },
  },
  error: {
    network: 'Network connection failed.',
    unauthorized: 'Unauthorized request.',
    forbidden: 'You do not have permission.',
    not_found: 'Not found.',
    server: 'A server error occurred.',
    error_group_r_exists: 'A requirement already exists in this group.',
  },
  settings: {
    system: {
      ai: {
        title: 'AI Settings',
      },
    },
    ai: {
      providers_title: 'Provider list',
      providers_hint: 'Higher rows take priority. The list order becomes the fallback order on failure or quota exhaustion. Reorder by dragging the handle or with the up/down buttons.',
      empty: 'No providers registered.',
      add_provider: 'Add provider',
      edit_provider: 'Edit provider',
      default_badge: 'Default',
      default_select_aria: 'Set as default',
      enabled: 'Enabled',
      disabled_label: 'Disabled',
      move_up: 'Move up',
      move_down: 'Move down',
      label_name: 'Name',
      label_exec_type: 'Execution type',
      label_kind: 'Kind',
      label_enabled: 'Enabled',
      label_cli_command: 'CLI command',
      magic_tool: 'Fill in the command for the selected CLI',
      magic_tool_error: 'Could not fill in the command.',
      magic_model_hint: 'Replace model_name in the command with the actual model name before saving.',
      skip_permissions_badge: 'Permission checks off',
      exec_mode_cli: 'CLI execution',
      exec_mode_api: 'API execution',
      view_command: 'View command',
      command_title: '{name} · Command',
      skip_permissions_cmd_warn: 'This CLI reads, writes and runs commands without asking.',
      delete_provider_title: 'Delete provider',
      delete_provider_body: 'Delete the "{name}" provider.',
      delete_provider_hint: 'Deleting it removes it from the fallback order.',
      label_api_base_url: 'API base URL',
      label_api_model: 'API model',
      label_api_key: 'API key',
      placeholder_name: 'e.g. Claude CLI',
      placeholder_cli_command: 'e.g. claude -p',
      placeholder_api_base_url: 'Leave blank to use the default URL for the kind',
      placeholder_api_model: 'e.g. claude-sonnet-5',
      placeholder_api_key: 'Enter the key',
      key_set_hint: 'Key registered (…{hint})',
      key_keep_hint: 'Leave blank to keep the existing key.',
      key_clear: 'Delete existing key',
      key_cleared: 'The key will be deleted on save.',
      key_none: 'No key registered',
      key_unreadable: 'Key unreadable - the encryption key changed. Enter the key again.',
      err_name_required: 'Enter a name.',
      err_kind_required: 'Select a kind.',
      err_cli_command_required: 'Enter the CLI command.',
      err_api_model_required: 'Enter the API model.',
      err_too_long: '{field} is too long: {len} characters, but the limit is {max}.',
      err_duplicate_name: 'A provider with this name already exists. Names differing only in letter case count as the same name.',
      err_too_many: 'You can register at most {max} providers.',
      saveerr_title: 'Could not save. Fix the entries below and save again.',
      saveerr_row: 'Row {row} “{name}” · {field}: {reason}',
      saveerr_row_noname: 'Row {row} · {field}: {reason}',
      saveerr_field: '{field}: {reason}',
      field: {
        name: 'Name',
        exec_type: 'Execution type',
        kind: 'Kind',
        cli_command: 'CLI command',
        api_base_url: 'API base URL',
        api_model: 'API model',
        api_key: 'API key',
        providers: 'Provider list',
        mode: 'Settings mode',
        default_provider_id: 'Default provider',
        default_provider_index: 'Default provider',
        target_agent_id: 'Target Agent',
      },
      reason: {
        required: 'This field is required.',
        required_for_cli: 'Required for the CLI execution type.',
        required_for_api: 'Required for the API execution type.',
        too_long: 'Too long. The limit is {max} characters.',
        duplicate_name: 'Duplicates another provider name. Names differing only in letter case count as duplicates.',
        too_many: 'Too many entries. You can register at most {max}.',
        unknown_exec_type: 'Unsupported execution type.',
        unknown_kind: 'This kind is not supported for the selected execution type.',
        unknown_mode: 'Unsupported settings mode.',
        bad_default: 'The provider chosen as default is not in the list.',
        required_for_remote_cli: 'Required for remote CLI.',
        invalid_target_agent: 'The selected Agent was not found.',
        target_agent_unavailable: 'The selected Agent is not available.',
        required_for_remote_api: 'Required for remote API.',
        target_agent_no_api: 'The selected Agent does not report API execution (ai_api). Pick an Agent that can run API calls.',
        invalid_url: 'Enter an address starting with http:// or https://, without spaces, credentials, or anything after ? or #.',
        required_for_custom: 'Required for a custom API.',
        // A personal local API is called by this server, so only a public address can be saved.
        private_address: 'A local API of my AI can use public internet addresses only. Internal addresses such as localhost, 127.x, 10.x, 172.16-31.x, 192.168.x or 169.254.x cannot be saved. Register an internal model as a remote API.',
      },
      toast_invalid: 'Some fields are invalid. Check each entry.',
      unsaved_badge: 'Unsaved',
      unsaved_confirm: 'You have unsaved changes. Leave without saving?',
      exec_type: {
        cli: 'CLI',
        api: 'API',
      },
      kind: {
        claude: 'Claude',
        copilot: 'Copilot',
        codex: 'Codex',
        openai: 'OpenAI',
        custom: 'Custom',
      },
    },
    users: {
      title: 'User Management',
      user_create_modal: {
        username_already_exists: 'This username is already in use.',
      },
    },
    project: {
      ai: {
        title: 'AI Settings',
      },
      git: {
        title: 'Git Repository Integration',
        repo_url: 'Repository URL',
        provider: 'Provider (optional)',
        secret: 'Password / token',
        base_branch: 'Base branch',
        author_name: 'Commit author name (optional)',
        author_email: 'Commit author email (optional)',
      },
    },
  },
  main: {
    requirement: {
      create: {
        title: 'Create Requirement',
        submit: 'Submit',
      },
    },
    design_handoff_dialog: {
      mention_batch: 'Worker, the next step is design-related. Please create the following types as a batch: {types}\nTarget: {docRef}',
    },
    tr2_body: {
      actions: {
        download: 'Download proposal',
        cancel: 'Cancel',
      },
      readiness: {
        code: {
          TR_HISTORY_RECOVERY_REQUIRED: 'Deletion or ordinary source changes are blocked until Time Machine source/Git/ledger recovery finishes.',
          TR2_ACTIVE_SOURCE_EFFECT: 'This document cannot be deleted while an active TR2 source effect remains. Cancel that effect with Time Machine first.',
          TR2_RETIRED: 'TR2 apply proposals are retired. Existing TR2 documents are read-only.',
        },
      },
      gate: {
        passed: 'passed',
      },
      errors: {
        load_failed: 'Could not load the proposal: {detail}',
      },
    },
    // structured test specification (TS) and test report (TSR).
    test_document: {
      // one run entry point (action bar / Case row), its state, and the report body.
      field: {
        expected: 'Expected result',
        actual: 'Actual result',
        evidence: 'Evidence',
      },
      verdict: {
        PASS: 'PASS',
        FAIL: 'FAIL',
        BLOCKED: 'BLOCKED',
        NOT_RUN: 'NOT_RUN',
      },
    },
    time_machine: {
      confirm: 'Reopen',
    },
    review_action_bar: {

      ai_running_hint: 'An AI run is in progress for this group. Actions are locked until it finishes.',
      ai_lease_orphaned_hint: 'The previous run ended abnormally and left its lock behind. Click [Release Lock] to continue.',
    },
    main_panel: {
      reject_mention_template: '## Rejected\n{docName} has been rejected.\nReason: {reason}',
    },
    next_action_modal: {
      mm_section_header: 'User message',
    },
    // QaHistoryDialog is back to being the Q&A-only full view
    // (rejection — "drop Q&A from it").
    // ReviewHistoryDialog (rejections) merged into a review/rejection-only full-history
    // dialog. the earlier implementation rejection:  the title wrongly said "Q&A" — it should say
    // "Review/Rejection" (2) AI review needs a fold like rejection does (3) Q&A moved
    // out to its own dialog (qa_history).
    // [Apply work plan]. Both design documents deferred the wording to
    // the T stage, so every sentence this feature shows lives together here.
    // the changes viewer opened by [Open changes] in the AC sidebar.
    git_errors: {
      network: 'Unable to reach the server. Check your connection and try again.',
      generic: 'The Git operation failed. Please try again.',
      base_dirty: 'The base checkout has uncommitted changes.',
      base_untracked_conflict: 'Untracked base files conflict with this operation.',
      dirty_worktree: 'The worktree has uncommitted changes ({n} files).',
      git_busy: 'Another Git operation is already in progress.',
      git_unavailable: 'Git is unavailable on the server.',
      review_not_found: 'The merge review could not be found.',
      review_not_ready: 'The merge review is not ready for this action.',
      restoration_verification_failed: 'The restored files could not be verified.',
      forbidden: 'You do not have permission to perform this Git operation.',
      invalid_state: 'This Git operation is not available in the current state.',
      invalid_request: 'The Git request is invalid.',
      workflow_revert_pending: 'A Time Machine rewind has not finished canceling an approved commit. Finish the commit cancel with [Retry commit cancel] on the proposal (TR2) first; until then this group cannot be rewound again or advanced.',
      // a branch moved after the merge started, so the review cannot be applied.
      stale_source: 'The source branch changed after this merge started, so the current review result cannot be applied as is. Abort this merge and start it again.',
      stale_target: 'The target branch changed after this merge started, so the current review result cannot be applied as is. Abort this merge and start it again.',
    },
    api_errors: {
      validation_failed: {
        kind_unsupported_kind: 'This CLI kind is not supported.',
        model_name_invalid_model_name: 'The model name is invalid.',
        generic: 'Please check your input.',
      },
      ai_repeat_count_out_of_range: 'The repeat count must be between {min} and {max}.',
    },
    git_finalize: {
      // proposal 1 — temporary artifacts excluded from the finalize commit.
      // the finalize-approval dialog's merge
      // target selector: it only shows where THIS approval actually goes (full
      // branch management lives in git_branch_manager instead).
      // target differs from the group's work base
      // shown only when a target other than the work base is chosen.
      // the conflict AI run ended without resolving the conflict.
      // the submission reached the server but this screen does not
      // know the result state it answered with (a screen older than the server, e.g.
      // a failed deploy build still serving the previous bundle). Saying nothing there
      // is what the operator experiences as "the button does nothing".
      failed: 'Git finalize failed',
    },
  },
  projects: {
    title: 'Projects',
    sub: 'Switch projects or create a new one.',
    new: 'New Project',
    new_card: 'Create New Project',
    search_placeholder: 'Search projects...',
    filter_all: 'All',
    filter_active: 'Active',
    filter_archive: 'Archived',
    current: 'Current',
    archived: 'Archived',
    open: 'Open',
    open_readonly: 'Open (Read-only)',
    archive: 'Archive',
    restore: 'Restore',
    time_minutes: '{n}m ago',
    time_hours: '{n}h ago',
    time_days: '{n}d ago',
    modal_title: 'New Project',
    form_name: 'Project Name',
    form_name_placeholder: 'e.g. MyProject',
    form_name_hint: 'Used for numbering. Letters, numbers, hyphens recommended.',
    form_desc: 'Description',
    form_desc_placeholder: 'Brief purpose or description...',
    optional: 'optional',
    form_color: 'Color',
    form_structure: 'Group Structure',
    structure_3: 'Structure 3 — Project/__ALL__/Group/Subgroup (recommended)',
    structure_4: 'Structure 4 — Project/__ALL__/Group',
    structure_1: 'Structure 1 — Project/Module/Group/Subgroup',
    structure_2: 'Structure 2 — Project/Module/Group',
    form_storage: 'Storage Path',
    storage_default: 'Use system default',
    storage_custom: 'Custom path',
    form_member: 'Initial Member',
    me: 'me',
    custom_path: 'Custom Path',
    create_btn: 'Create Project',
    toast_name_required: 'Please enter a project name.',
    toast_created: 'Project "{name}" has been created.',
    toast_archived: 'Project has been archived.',
    toast_restored: 'Project has been restored.',
    toast_error: 'An error occurred while creating the project.',
    toast_state_error: 'Could not change the project status.',
    label_display_name: 'Display name',
    label_id: 'Project ID',
    button_suggest_id: 'Suggest ID',
    error_id_format: 'Only lowercase letters, digits, hyphen, underscore',
    toast_romanize_empty: 'No romanization result. Enter manually.',
  },
  modules: {
    label_display_name: 'Display name',
    label_id: 'Module ID',
    button_suggest_id: 'Suggest ID',
    error_id_format: 'Only lowercase letters, digits, hyphen, underscore',
    toast_romanize_empty: 'No romanization result. Enter manually.',
  },
} as const

