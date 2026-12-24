# Architecture and safeguards

## One inbound call

1. The browser displays the disclosure, then starts either a local simulation or a Voice Live session.
   The relay accepts mono, little-endian 24 kHz PCM. The Entra credential never reaches the browser.
2. Voice Live handles turns and streams audio. Barge-in flushes pending browser playback. Only
   completed, non-interrupted function calls are evaluated; duplicate tool call IDs are ignored.
3. Each tool is narrowly scoped to a synthetic order or a predefined handoff reason. The browser shows
   the policy code returned by the tool, independently of the assistant's wording.
4. The caller confirms handoff from the UI. The policy layer creates one ticket per call and stores
   a UUID, fixed reason, optional sample order ID, timestamp and status in SQLite. It does not store
   audio, messages or full transcripts.
5. The relay disconnects the AI session and stops sending audio upstream. A single associate claims
   the ticket; the relay routes audio or text between that associate and the active caller. An abandoned
   claim is returned to the queue. An offline caller is marked offline, not silently reconnected.

## Controls and deployment boundaries

- Browsers can access the local app only through `127.0.0.1`; WebSocket upgrades require a matching
  Origin. The caller and associate are roles for a trusted local demonstration, **not authenticated
  identities**. Other processes or people with access to the same machine are outside this boundary.
- A model may misstate facts or claim a transfer. Trust the policy evidence and the queue state. No API
  for payments, refunds, returns, or real orders exists in this accelerator.
- A process restart preserves queue metadata and resets unowned claims. Calls themselves are ephemeral.
  The demo caps socket count and message size and closes sockets after 15 minutes.
- To move past the demo, measure first-response time, interruption recovery, completed transfers,
  and human corrections separately. Add an authenticated ACD/CRM, audit ownership transitions,
  select retention policies, and test lost-media and no-associate fallback before production.
