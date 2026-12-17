# Talking to Navi

In a regular chat, select the waveform (**Call Navi**) beside the microphone. If you already have text or attachments, look under **＋**. Opening the panel checks availability and leaves the microphone off. Temporary chats omit these controls.

| Goal | Choose | What happens |
|---|---|---|
| Ask Navi a question or open a page | **Start voice chat** | After a pause, each finalized turn is sent automatically. The conversation is saved in chat. |
| Review a transcript before sending | **Dictate without sending** or **Dictation and other voice options** | Edit the draft, then choose **Move to chat draft**. You decide when to send. |
| Add a short phrase to text you are typing | The microphone in the composer | The transcript is appended to your draft. |

## Voice chat

Use a browser with speech recognition, an online connection and microphone access. Allow the microphone when prompted. Without browser recognition the waveform opens the draft editor directly. Voice chat uses the same assistant and permissions as text chat. It works independently of the optional OpenAI Realtime service.

1. Wait for **Listening** and say “Open Work.” Pause briefly. Orbit shows interim words in the voice bar and sends only the final text. Unsent text and attachments stay in the composer. Voice chat leaves web search off.
2. When a project is selected, ask “What’s still open in this project?” Navi can navigate between areas and answer using accessible records. If navigation collapses chat, use **Return to chat** on the floating bar.
3. Try “Create a task to review the sample.” A pending proposal ends voice chat and opens the confirmation card. Check the details in chat before applying it. Even in **Automatic** mode, speech cannot approve a proposal or directly change tasks or preferences. **Suggest only** gives advice. Some requests, including expense changes and reminders, require a separate message in text chat.

Navi pauses listening while processing and reading a reply. Tap the square (**Stop playback**) to interrupt. Listening resumes unless muted. Use the microphone on the bar to mute or unmute. Muting discards speech still waiting to be sent. Long replies are shortened for playback. The full reply stays in chat even when speech synthesis is unavailable.

Each turn can contain up to 2,000 characters. The session ends after 10 minutes or 90 seconds of inactivity. Tap **End call** to stop. Hiding the page, going offline or manually switching areas or tasks also ends the session. Ending a session cannot recall a turn already sent. If a reply is lost, Orbit checks the request receipt without resending the turn. Check chat history before repeating yourself.

Your browser's speech service may process microphone audio. Orbit sends the recognized text and page context through the regular chat service, which may use the configured model gateway. The browser reads replies aloud and prefers a local voice when available. Choose dictation for anything you want to check before sharing with Navi.

## Short dictation

Chat, Quick Import and the ledger let you cancel while waiting for microphone access, recording or transcribing. Finishing a recording sends the clip to Orbit for transcription. Recording stops after two minutes. Browsers without recording support may use their own speech recognition. Chat keeps typed text and temporarily disables sending, including Enter. Hiding the tab, going offline or switching the selected task cancels pending dictation. Late results cannot extend what you typed in another task of the same project. If the browser permission prompt remains open, a later grant releases its audio tracks immediately. Cancelling cannot recall audio that already reached the service.

## Dictation and other voice options

Choose **Start browser dictation** when available or type directly into the panel. Try “机场大巴一千五百日元，顺便告诉同行我到了” and then “改成一千三，别发消息”. Inspect the updated JPY amount and the removed notification before handing the draft to chat. Handoff preserves existing chat text. Review the destination and sharing settings before sending. Changing the conversation or hiding the tab ends capture.

The panel remembers the reply that was visible when you opened it. It shows the project and task for task conversations. If that task changes or disappears while the project stays open, capture stops. Use **Copy text** before closing to keep the draft. Orbit prevents moving that text into the project chat by mistake. If the chat was empty, a reply arriving from another tab cannot become the target of a later “share this” or “shorten that” request. A failed availability check can be retried without leaving the editor.

Captions follow speaking order. Scroll up to read them and return to the bottom to follow live speech. A missing turn, an ambiguous amount or a manual edit during recognition may require a manual correction before handoff. The panel keeps late speech in the captions. A typed correction stays visible when you start listening again. If the draft changes, edit or clear the correction before continuing.

If you release push-to-talk and no speech is recognized, the current draft stays visible. To use a previously reviewed draft, edit it or explicitly keep the original. Cancelling a recording leaves the previous draft's review status unchanged. Returning a draft to chat never sends it.

When you cancel a request to send a message, the local draft editor can remove one clear instruction and retain separate details such as a fare or a personal reminder. If it detects conflicting recipients, another outgoing instruction or unclear wording, it keeps the original and shows the correction for review. Edit the draft before returning it to chat. This check operates on the transcript locally. It cannot undo a message you already sent.

If enabled, **Start live call** opens a separate paid OpenAI Realtime session inside this draft panel. The provider can respond to speech but has no Orbit tools or access to workspace records. The transcript still requires manual handoff and sending. Test this option with a separate non-demo account. Check microphone denial, interruptions, caption corrections and microphone release on your own device.

## Optional OpenAI Realtime setup

In [Ops → External services](integrations.md), use a dedicated OpenAI project key and check model access before enabling live calls. The switch controls new Realtime calls only. Turning it off leaves Navi voice chat and dictation available. The check requests model metadata only. Live calls send audio directly from the browser to the provider. Check [regional availability](https://developers.openai.com/api/docs/supported-countries) for the service and users before activation.

From the repository root, run `.venv/bin/python scripts/check_orbit_integrations.py` with the same environment variables as the server. Check `realtime_voice.ready` and its issue codes. The command makes no requests, prints no secrets and returns 1 if any check is incomplete, including optional Google integrations. A ready configuration still requires a microphone and provider test.

| Server setting | Meaning |
|---|---|
| `ORBIT_CALL_ENABLED` | Set to `1` to enable the OpenAI option. The demo environment disables it. |
| `ORBIT_CALL_OPENAI_API_KEY` | Server-only key for an OpenAI project with Realtime access. Supply through the deployment's existing secret mechanism. |
| `ORBIT_CALL_SECONDS` | Draft panel session time for browser dictation and Realtime, default 600 seconds, clamped to 30–600. |
| `ORBIT_CALL_MAX_REPLIES` | Realtime responses per panel connection, default 12, clamped to 1–24. Each reply requests at most 160 output tokens. |

Use a secure browser origin with microphone access. A permitted browser can offer its own Web Speech recognition after a separate click. Recognition availability and processing depend on the browser. The user can explicitly play the draft through system speech synthesis. Keep the text editor and original short dictation reachable for devices where a speech service refuses permission or cannot recognize speech.

OpenAI charges for usage, including input audio and transcription. The time, starts-per-hour and reply limits are usage controls. The displayed reply budget is neither a price quote nor a hard monetary ceiling. Verify provider pricing and project retention before enabling Realtime and monitor spend in the provider account. [OpenAI pricing](https://developers.openai.com/api/docs/pricing) · [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data)

## Draft panel and Realtime privacy

- Orbit checks the account's six Realtime starts in a rolling hour before requesting the microphone. Another tab may use the final start, so the server rechecks inside the transaction that reserves the call. A failed provider attempt counts. A cancellation received before an offer does not. When the countdown ends Orbit checks availability without reconnecting. Typing and supported browser dictation stay available.
- An interrupted microphone or a browser-aborted recognition session stops capture. Restart manually when ready. Text already confirmed in the editor remains available. Releasing a button after an interruption cannot add the unfinished utterance to the draft.
- The browser posts a WebRTC offer to `POST /api/orbit-call`. Orbit exchanges SDP as multipart `sdp` and `session` fields with OpenAI `POST /v1/realtime/calls`. Only the answer SDP and Orbit receipt status return to the browser. The server extracts the provider call ID from `Location` and uses `POST /v1/realtime/calls/{call_id}/hangup` on close or expiry. The official sideband endpoint is `wss://api.openai.com/v1/realtime?call_id=…`. This integration uses REST for lifetime control and grants the voice session zero workspace tools. [WebRTC guide](https://developers.openai.com/api/docs/guides/voice-webrtc) · [Server controls](https://developers.openai.com/api/docs/guides/voice-server-controls) · [Hang up a call](https://developers.openai.com/api/reference/resources/realtime/subresources/calls/methods/hangup)
- A VAD speech start or push-to-talk interruption mutes local playback immediately, cancels the active response, clears its audio buffer, and ignores late captions for that response. Push-to-talk disables VAD and waits for a clean input buffer when switching modes or cancelling. A prepared press opens the track immediately. Release stops capture and commits the buffer. A press held during a pending reset shows microphone preparation until the reset completes. The browser uses completed user transcription for draft changes. The panel preserves older transcript lines so the user can compare the correction. [VAD](https://developers.openai.com/api/docs/guides/realtime-vad) · [Realtime conversations](https://developers.openai.com/api/docs/guides/realtime-conversations)
- The authenticated SQLite receipt stores an Orbit operation ID, owner, timing, state and temporary provider call ID. Repeating the offer ID returns the receipt instead of creating another provider session. Reconnect checks the previous lease and, when necessary, asks the server to end it before making a fresh connection. During an active call, a separate row references the originating session by its existing hash. Logging out on a different device leaves the call alone. The server rechecks the session before returning the provider answer and removes the reference after hangup. Calls created before this binding keep their original expiry.
- Going offline, hiding the tab or reaching the inactivity limit stops capture. Reconnection requires a click. If hangup fails during a network interruption, the same page can retry that operation once on network recovery, even with the panel closed. Leaving the page, changing accounts, invalidating the session or reaching the retry deadline cancels this retry.
- With the provider key present, the server checks for expired calls, revoked sessions, disabled accounts and unfinished hangups on startup and periodically. A short database reservation prevents duplicate in-flight hangups across workers without holding a transaction open during network requests. Cleanup continues when new calls are disabled. A new offer also checks the owner's expired lease.
- Orbit's call module keeps audio and SDP out of SQLite and keeps captions and unconfirmed text in memory until the panel closes. Only explicit text handoff enters the existing chat draft store. The selected trip or ledger name stays in the UI. Reconnect on the same panel keeps the current draft and captions, without replaying audio or prompts to the provider. Closing or reloading the panel discards an untransferred draft.
- The transcript can be wrong, especially with multiple speakers or mixed languages. The call updates an unambiguous JPY correction in place and drops a recognized cancelled notification clause. For ambiguous edits, it locks the handoff until the user reviews the editor. Payment, allocation, shared actions and actual delivery receipts follow existing chat behavior.

## Offline verification

After building the web client, run `.venv/bin/python scripts/verify_voice_chat.py` to exercise automatic turns, navigation, interruption, mute, proposal review and microphone denial with simulated speech in Chrome. Run `.venv/bin/python -m pytest -q tests/test_voice_turn.py` to check permissions, receipt replay and protection against direct writes.

Run `node scripts/verify_call_transport.mjs` to exercise delayed input acknowledgements, playback, cancellations and interrupted hangups. Use `.venv/bin/python scripts/verify_call_handoff.py` to check task changes, stale corrections, offline editing and draft handoff in the built application. Run `.venv/bin/python scripts/verify_dictation_lifecycle.py` after building the web client to check short dictation with simulated media and transcription on desktop and phone layouts.

Run `.venv/bin/python -m pytest -q tests/test_orbit_call.py` for the isolated auth, CSRF, signaling, deadline and idempotence cases. Run `.venv/bin/python scripts/verify_orbit_call.py` for the Chromium component matrix. It builds into a temporary directory and intercepts browser requests, media and speech APIs locally. These checks do not measure live WebRTC quality, recognition accuracy or real billing.
