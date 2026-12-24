# Real-time Voice Call Center

**Resolve routine calls. Give people the exceptions.** Northstar Outfitters is a fictional retailer.
Its AI assistant can check a shipment or preliminary return eligibility. A caller can reach an
associate without opening another call. The assistant can suggest a handoff; it cannot enqueue one,
issue a refund, or make a final decision about a return.

![Caller, Voice Live, policy tools and associate desk](docs/architecture.svg)

## Quickstart

From `accelerators/voice`, with Node.js 24 or newer:

```sh
npm ci
npm start
```

Open **http://127.0.0.1:8780** and start a simulated call. Open the **Associate desk** link in a second
tab:

1. Select **Track NS-1042**. The caller sees a shipment estimate and the `SHIP-01` policy.
2. Select **Check return eligibility**. The answer for `NS-1806` is preliminary; no return is started.
3. Select **Report a missing package**. No ticket appears yet. Choose **Talk to an associate** to confirm.
4. Claim the ticket on the desk, send a message to the caller, and resolve it. If the associate closes
   their tab before resolving, the ticket becomes claimable again.

This simulation needs no Azure account and does not invoke an AI model. To speak instead of typing,
set up [Azure AI Voice Live](docs/deployment.md) and select **Start live voice**. After the associate
claims a live call, both participants can enable their microphones and speak directly.

## How it works

| Layer | Responsibility |
| --- | --- |
| Browser | Shows the AI disclosure, starts the call, captures and plays audio, and provides an explicit handoff control. |
| Voice Live | Handles conversation, turn detection, and read-only tool calls. The browser stops playback when the caller interrupts. |
| Policy and queue | Accepts only declared tools and sample order IDs. It creates one ticket per call on explicit caller confirmation, not on model output. |
| Associate desk | Claims and resolves tickets. After handoff, the relay disconnects Voice Live and routes the active caller and associate directly. |

See [architecture and safeguards](docs/architecture.md), [deployment and live verification](docs/deployment.md),
and the [transparency FAQ](TRANSPARENCY_FAQ.md).

## Adapt and evaluate

The [retail scenario](scenarios/retail.json) owns the fixtures, policies, and allowed handoff reasons.
Read the [scenario guide](scenarios/README.md) before connecting a real system of record. Run
`npm test` for policy, persistence, WebSocket, and audio-routing contracts, and `npm run eval` for
the [offline scenario gate](evals/dataset.json). Offline results do not measure model quality or speech latency.
