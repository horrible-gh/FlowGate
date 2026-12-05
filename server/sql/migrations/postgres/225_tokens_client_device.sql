-- 225_tokens_client_device.sql (postgres)
-- flowgate.v02test.0091 (0002-CH): the screen a chat AI call was made from -- 'mobile' (the phone / tablet screen)
-- or 'desktop' (NULL = not told: an older browser, a server-started call, any other scope). Fixed on the chat token
-- at issue time. A chat called from the mobile screen works in the chat alone: its instructions, help and AI API
-- carry no card surface (flowgate.account.identity.tokens.client_device).
-- DOWN: ALTER TABLE tokens DROP COLUMN client_device;
ALTER TABLE tokens ADD COLUMN IF NOT EXISTS client_device TEXT;
