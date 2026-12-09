-- 228_user_designer_view_tabs.sql (mysql)
-- flowgate.v02test.0163 (F163-3): the Designer's right-hand tab order and the tabs taken out into floating windows --
-- two more columns on the user_designer_view row (migration 227), one value per person.
-- Read and written through GET/PATCH /api/v1/me/ui-settings (designer_right_tab_order / designer_right_tab_floating,
-- comma-joined strings of the keys conversation / palette / git / file).
--
-- The default is a schema default here, unlike 227's other columns, because an existing row has to take it: every
-- row written before this migration reads back as the order conversation,palette,git,file with only the file tool
-- floating. The rules (all four keys exactly once in the order; the floating list a duplicate-free subset in that same
-- order, empty allowed) live in flowgate/account/settings/ui/service.py only; a stored value that breaks them reads back
-- as the default.
--
-- Additive only. DOWN: ALTER TABLE user_designer_view DROP COLUMN right_tab_floating;
--                      ALTER TABLE user_designer_view DROP COLUMN right_tab_order;
ALTER TABLE user_designer_view ADD COLUMN right_tab_order VARCHAR(64) NOT NULL DEFAULT 'conversation,palette,git,file';
ALTER TABLE user_designer_view ADD COLUMN right_tab_floating VARCHAR(64) NOT NULL DEFAULT 'file';
