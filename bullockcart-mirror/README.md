# Bullock Cart static mirror publisher

This automation visits the public Google Apps Script deployment, captures the rendered Live Lineup, Past Events Archive, Star & Poop Policy and About tabs, and assembles them into a static HTML page.

The public mirror is written to `bullockcart-live/index.html`. It is a read-only snapshot and does not accept bookings, attendance confirmations or payments. Those actions remain on the original Apps Script / Google Forms / WhatsApp workflow.

## Refresh behavior

- Scheduled approximately every 10 minutes (GitHub may delay scheduled jobs).
- Can also be run manually from the Actions tab.
- Commits a new snapshot only when the captured page changes.
- Refuses to replace the previous good page if a section is missing or appears empty.

The source Apps Script URL is configured in `scripts/bullockcart_capture.py`.
