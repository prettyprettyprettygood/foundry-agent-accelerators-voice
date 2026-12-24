# Transparency FAQ

**Am I speaking to a person?** The caller sees an AI disclosure before starting. The assistant is
replaced by a person only after the caller confirms and an associate claims the handoff.

**Can it make decisions about my order?** No. It reads synthetic order status and preliminary
eligibility. It cannot change an order, issue a refund, or deny a request.

**What is recorded?** The demo database stores handoff metadata, not voice or conversation text.
Conversation is displayed in the browser for the session. When live voice is enabled, audio is
processed by Azure AI Voice Live until handoff; review the applicable Azure terms and
[Voice Live documentation](https://learn.microsoft.com/azure/ai-services/speech-service/voice-live).
Do not supply real or sensitive data.

**What should I do if speech recognition or the answer is wrong?** Check the sample number or
ask for an associate. The text simulation is available without Azure or a microphone.

**Does this support phone calls?** No. The demo uses browser-to-browser handoff. A real phone channel
needs a telephony integration, approved disclosures, and production security and retention controls.
