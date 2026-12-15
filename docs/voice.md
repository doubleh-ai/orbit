# Orbit Copilot voice calls

OrbitCall adds an opt-in foreground call beside the existing short dictation button. Opening the panel reads a same-origin availability endpoint. A separate start button enables the microphone and, for OpenAI, starts a paid WebRTC session. The text editor is available from the moment the panel opens.

## Try a call

Open a regular Copilot conversation and choose **Copilot call** beside dictation. Temporary chats omit the call control. In a demo workspace, use browser speech when available or type directly into the panel. Try “机场大巴一千五百日元，顺便告诉同行我到了” and then “改成一千三，别发消息”. Inspect the updated JPY amount and the removed notification before handing the draft to chat. Handoff preserves existing chat text. Review the destination and sharing settings before sending. Changing the conversation or hiding the tab ends capture.

To try the paid provider, configure a separate non-demo environment and use a test account. Check microphone denial, interruptions and caption corrections on your own device. Verify that ending the call releases microphone access and that returning from the background requires a new click. A successful text handoff alone says nothing about audio latency.

## Provider setup

From the repository root, run `.venv/bin/python scripts/check_orbit_integrations.py` with the same environment variables as the server. Check `realtime_voice.ready` and its issue codes. The command makes no requests, prints no secrets and returns 1 if any check is incomplete, including optional Google integrations. A ready configuration still requires a microphone and provider test.

| Server setting | Meaning |
|---|---|
| `ORBIT_CALL_ENABLED` | Set to `1` to enable the OpenAI option. The demo environment disables it. |
| `ORBIT_CALL_OPENAI_API_KEY` | Server-only key for an OpenAI project with Realtime access. Supply through the deployment's existing secret mechanism. |
| `ORBIT_CALL_SECONDS` | Session time, default 600 seconds, clamped to 30–600. |
| `ORBIT_CALL_MAX_REPLIES` | Realtime responses per panel connection, default 12, clamped to 1–24. Each reply requests at most 160 output tokens. |

Use a secure browser origin with microphone access. A permitted browser can offer its own Web Speech recognition after a separate click. Recognition availability and processing depend on the browser. The user can explicitly play the draft through system speech synthesis. Keep the text editor and original short dictation reachable for devices where a speech service refuses permission or cannot recognize speech.

OpenAI charges for usage, including input audio and transcription. The time, starts-per-hour and reply limits are usage controls. The displayed reply budget is neither a price quote nor a hard monetary ceiling. Verify provider pricing and project retention before enabling Realtime and monitor spend in the provider account. [OpenAI pricing](https://developers.openai.com/api/docs/pricing) · [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data)

## Connection and privacy

- The browser posts a WebRTC offer to `POST /api/orbit-call`. Orbit exchanges SDP as multipart `sdp` and `session` fields with OpenAI `POST /v1/realtime/calls`. Only the answer SDP and Orbit receipt status return to the browser. The server extracts the provider call ID from `Location` and uses `POST /v1/realtime/calls/{call_id}/hangup` on close or expiry. The official sideband endpoint is `wss://api.openai.com/v1/realtime?call_id=…`. This integration uses REST for lifetime control and grants the voice session zero workspace tools. [WebRTC guide](https://developers.openai.com/api/docs/guides/voice-webrtc) · [Server controls](https://developers.openai.com/api/docs/guides/voice-server-controls) · [Hang up a call](https://developers.openai.com/api/reference/resources/realtime/subresources/calls/methods/hangup)
- A VAD speech start or push-to-talk interruption mutes local playback immediately, cancels the active response, clears its audio buffer, and ignores late captions for that response. Push-to-talk disables VAD, clears the input buffer before opening the track, and commits it on release. The browser uses completed user transcription for draft changes. The panel preserves older transcript lines so the user can compare the correction. [VAD](https://developers.openai.com/api/docs/guides/realtime-vad) · [Realtime conversations](https://developers.openai.com/api/docs/guides/realtime-conversations)
- The authenticated SQLite receipt stores an Orbit operation ID, owner, timing, state and temporary provider call ID. Repeating the offer ID returns the receipt instead of creating another provider session. Reconnect checks the previous lease and, when necessary, asks the server to end it before making a fresh connection. The browser also closes on tab hide and inactivity, and no microphone restart occurs when the tab becomes visible. The browser closes its peer independently. With the provider key present, the server checks for expired calls and unfinished hangups on startup and periodically in small batches. Cleanup continues when new calls are disabled. A new offer also checks the owner's expired lease.
- Orbit's call module keeps audio and SDP out of SQLite and keeps captions and unconfirmed text in memory until the panel closes. Only explicit text handoff enters the existing chat draft store. The selected trip or ledger name stays in the UI. Reconnect on the same panel keeps the current draft and captions, without replaying audio or prompts to the provider. Closing or reloading the panel discards an untransferred draft.
- The transcript can be wrong, especially with multiple speakers or mixed languages. The call updates an unambiguous JPY correction in place and drops a recognized cancelled notification clause. For ambiguous edits, it locks the handoff until the user reviews the editor. Payment, allocation, shared actions and actual delivery receipts follow existing chat behavior.

## Offline verification

Run `.venv/bin/python -m pytest -q tests/test_orbit_call.py` for the isolated auth, CSRF, signaling, deadline and idempotence cases. Run `.venv/bin/python scripts/verify_orbit_call.py` for the Chromium component matrix. It builds into a temporary directory and intercepts browser requests, media and speech APIs locally. These checks do not measure live WebRTC quality, recognition accuracy or real billing.
