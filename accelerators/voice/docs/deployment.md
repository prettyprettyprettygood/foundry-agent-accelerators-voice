# Run with Azure AI Voice Live

The default quickstart is a local application. This guide connects it to an **existing** Azure AI
Services or Microsoft Foundry resource; it does not provision infrastructure or expose the application
on a network. Check the [Voice Live supported models and regions](https://learn.microsoft.com/azure/ai-services/speech-service/voice-live)
before choosing a resource. Azure usage may incur charges.

## Configure and run

Install Azure CLI and Node.js 24+. Sign in to an account with the resource's Voice Live data-plane
permission (see [Voice Live authentication](https://learn.microsoft.com/azure/ai-services/speech-service/voice-live-how-to#authentication)).
The local server acquires an Entra token through Azure CLI; no browser token or API key is required.

From `accelerators/voice`:

```sh
az login
npm ci
export VOICE_LIVE_ENDPOINT=https://YOUR-RESOURCE.services.ai.azure.com
export VOICE_LIVE_MODEL=gpt-realtime
npm start
```

Use the base resource endpoint, not a project URL. A `cognitiveservices.azure.com` resource endpoint
also works. `VOICE_LIVE_MODEL` identifies a Voice Live model supported by your resource and region.
The relay uses the `2025-10-01` API. If both voice settings are unset, only simulation is offered.
Optional settings: `PORT` (default `8780`) and `VOICE_DB` (default `voice-demo.sqlite`).

## Verify the live path

1. Open the caller console and the associate desk. Use headphones to avoid feedback.
2. Select **Start live voice**, allow microphone access, and ask “Where is N S one zero four two?”
   Expect a grounded shipment estimate and `SHIP-01` in the policy evidence panel.
3. Interrupt a longer answer. Verify pending audio stops and your next turn is heard.
4. Ask for a person. Verify no ticket appears until you select **Talk to an associate**.
5. Claim the ticket, enable/unmute both microphones, and verify audio in both directions. Resolve the
   ticket and verify the microphones stop. Do not use real order IDs or share personal information.

If the connection fails, check the CLI tenant, resource permissions, model and region. The caller can
still request an associate or restart in simulation. If microphone permission fails, use the loopback
URL exactly as shown, check browser permissions, and retry.

## Teardown and production boundary

Stop with Ctrl+C. To clear demo metadata, delete only the configured SQLite file once the app is
stopped. No resources are created by this guide.

Do not publish the local relay or use it for live customers. A production version needs authenticated
agent and caller identities, managed identity, TLS, an authorized system of record, durable session and
queue ownership, measured capacity, and agreed retention/consent policies. Public phone numbers and
PSTN/ACD are not included; integrate a supported telephony platform and validate its transfer and
fallback behavior before using it.
