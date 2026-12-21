-- Remote CLI worker credential, delivered to the Agent as a separate header line so it never
-- appears in the prompt text or on a process command line. Scrubbed with stdin_text.
ALTER TABLE agent_jobs ADD COLUMN auth_header TEXT NULL;
