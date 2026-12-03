# Artemis site form notifications to the founder

The notifier independently reads committed metadata from the production SQLite
database. Crete enquiries (including the registration alias), Tenerife waitlist
and calculator enquiries, the Tenerife join page and website newsletter-only
submissions are recognised. Newsletter membership confirmations/unsubscribes are
self-service; they do not generate a second lead alert. The relay never changes
the application, project-team Telegram, existing email/CRM pipeline or old rows.

Operate on the Artemis VPS only. Install the script to
/usr/local/sbin/artemis-founder-form-notifier.py and the corresponding service
and timer in the systemd units directory. Before the first activation, create
/etc/artemis/founder-form-notifier.since as a root-owned 0600 file containing the
UTC cutover (ISO-8601 with offset); preserve this file on redeploy. Verify
the project's existing allowlisted WAHA notifier by running the script with
--check-route, which makes read-only Telegram calls. The timer checks every
minute. Never backfill pre-cutover rows or send fake leads to prove the route.

Only form type and a stable opaque reference reach the founder group.
Client fields (including names and contact details) remain in the existing intake.
The private SQLite state records delivery for each reference; pending/uncertain
means review the verified group before resolving, never repeat blindly.
