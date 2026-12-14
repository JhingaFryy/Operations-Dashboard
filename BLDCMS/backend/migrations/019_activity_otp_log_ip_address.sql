-- Adds IP address / device (User-Agent) columns to the two Dashboard-visible audit tables, so an
-- Admin/Supervisor can trace which device/network any logged action or OTP request came from -
-- needed to investigate suspected unauthorized activity. Purely additive, nullable (existing rows
-- simply have no value, exactly like every other historical row that predates a new optional
-- column in this schema) - no behavior change to anything that already reads these tables.
--
-- The value itself was already being captured correctly for every request that reaches the
-- backend (app.core.request_context, populated from the real client IP - Nginx's
-- X-Real-IP/X-Forwarded-For, already forwarded by deploy/nginx/bldcms.conf and already honored by
-- Uvicorn's proxy-trust of loopback - confirmed against real production log entries showing real
-- LAN IPs, not 127.0.0.1) and was already written into activity.log/security.log's JSON lines -
-- this migration just makes it queryable from the same activity_logs/otp_logs rows the Dashboard
-- already reads, instead of only being visible by grepping a log file.

ALTER TABLE activity_logs ADD COLUMN IF NOT EXISTS ip_address VARCHAR(45);
ALTER TABLE activity_logs ADD COLUMN IF NOT EXISTS user_agent VARCHAR(500);

ALTER TABLE otp_logs ADD COLUMN IF NOT EXISTS ip_address VARCHAR(45);
ALTER TABLE otp_logs ADD COLUMN IF NOT EXISTS user_agent VARCHAR(500);
