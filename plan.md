# Fraud Shield — Hackathon Plan

> Status: written **before** the brief is opened (kickoff 5 Dec 2026). Everything below is a default to adapt to the actual
> problem statement, not something to force onto it. Re-read the brief's **Constraints** section before writing any code.

---

## 0. First 30 minutes after the brief drops

1. Read the brief twice. Write down, in one line each:
   - **Who** is the victim (elderly parent? student? small business owner?)
   - **Which channel** (phone call, WhatsApp video, SMS + call, UPI collect request?)
   - **The moment** they need help (during the call? right after? before paying?)
   - **The hard "shouldn't"s** (e.g. no recording without consent, no storing data, must work offline, must be multilingual)
2. Map it onto one of the tracks in §3. Pick one. Don't build two.
3. Write the demo script (§6) *before* the code. The demo is what gets scored.

---

## 1. What judges said they'll score

- Works for a **scared, rushed, non-technical** person, **in the moment**.
- "A tool only an engineer could use won't score well."
- Built during the event: **no pre-built projects**. Our own prior OSS code (TuxVoice etc.) must **not** be pasted in;
  the *know-how* is fine, the repo is not. Write fresh code and say so if asked.

Implication: the UX (one button, plain language, Hindi/regional, clear next step) matters more than model accuracy.

---

## 2. Our unfair advantage: DSP + voice/video spoofing know-how

We've built voice modulation (pitch / formant shifting) and fake-camera injection (v4l2loopback). That means we know
**how the attack works and where it breaks**. Use it in three ways, in order of value:

### 2a. Active "liveness challenges" (the key idea)
Passive deepfake detection is unreliable (codecs, compression and phone audio wreck most detectors, and models lag
new generators). Instead, tell the victim to **ask the caller to do things real-time fakes are bad at**:

| Challenge for the caller | Why it breaks the fake |
|---|---|
| "Turn your head fully sideways" | Face-swap models are trained on frontal faces; profile views warp or glitch |
| "Wave your hand slowly in front of your face" | Occlusion makes face-swap masks flicker or bleed |
| "Hold your ID card next to your face, now tilt it" | Hard to do with a looped / injected video feed |
| "Hum a tune / sing low then high" | Voice conversion and pitch shifters lose tracking, formants smear, robotic artifacts appear |
| "Say this random sentence: *'neela pankha teen baje'*" | Pre-recorded clips can't respond; live TTS adds a noticeable lag |
| "Whisper the next sentence" | Most voice clones can't do unvoiced or whispered speech well |
| "Call me back on the number printed on the bank's site" | Defeats every spoof, AI or not. **Always the last step.** |

The app shows **one challenge at a time** in big text, and the victim reads it out. That's a usable, explainable,
non-engineer feature, and nobody else in the room is likely to have the DSP intuition to design it well.

### 2b. Light signal-level analysis (supporting evidence, never the verdict)
If the brief involves analysing audio, compute cheap features on short windows:
- pitch (F0) contour: unnaturally flat or quantised pitch, abrupt jumps
- spectral flatness / high-band energy cut-off (TTS vocoders often roll off oddly)
- jitter/shimmer too low (too clean) for a "phone call from a police station"
- background noise that's perfectly stationary, or missing entirely

Output: a soft "voice sounds synthetic: low / medium / high" hint, combined with the script analysis (§4).
**Never** show a confident "this is a deepfake" claim from this alone.

### 2c. Red-team demo rig
Use a pitch/formant shifter plus v4l2loopback **during the demo** to play the scammer live ("fake CBI officer" on a video
call). Then show our app catching it through the challenges and the script analysis. A live attack-then-defence demo is far
more convincing than slides. Build this fresh at the event; keep it small (a ffmpeg → v4l2loopback pipe plus a simple
pitch shift is enough). Note: v4l2loopback is Linux-only, so on macOS use OBS Virtual Camera instead.

---

## 3. Likely problem tracks and what we'd build

| If the brief is about… | Build |
|---|---|
| **"Digital arrest" / fake police, CBI, ED, customs video calls** | Call companion: listens on speakerphone, flags the scam script, gives liveness challenges, then "hang up, call 1930" |
| **Voice-clone "family emergency"** ("Mummy, I'm in trouble, send money") | Family safe-word setup, a "call them back on their saved number" flow, plus challenges |
| **Bank / KYC / UPI / courier scams** | Message + call checker: paste or forward an SMS or screenshot and get a verdict, the red flags, and the official number |
| **Investment / task scams (Telegram, WhatsApp)** | Chat screenshot analyser plus a "too good to be true" explainer |
| **Deepfake video of a celebrity or official** | Video clip checker (frame artifacts, lip-sync mismatch) plus a source-verification checklist |

Default if unclear: **the call companion**, which covers the first two rows and uses §2a.

---

## 4. Default architecture (call companion)

```
 Phone on speaker ──► Web app / PWA (mic)
                          │
                          ├─► Streaming STT (Hindi + English + Hinglish)
                          │        │
                          │        ▼
                          │   LLM "scam-script" classifier (every ~10 s of transcript)
                          │     - authority claim (police/CBI/bank/TRAI/customs)
                          │     - urgency / threats (arrest, account freeze)
                          │     - isolation ("don't tell anyone", "stay on video")
                          │     - payment / OTP / screen-share / app-install request
                          │
                          ├─► DSP features (§2b) on audio frames ──► synthetic-voice hint
                          │
                          ▼
                    Risk meter: 🟢 / 🟡 / 🔴, with ONE plain-language sentence
                          │
                          ▼
              Action panel: challenge card (§2a) · "Hang up" · Call 1930 · Call family
```

**Stack (fast to build, no app store):**
- Frontend: single-page web app / PWA (React or plain HTML+JS), works on a phone browser, big touch targets
- STT: Whisper (API or `whisper.cpp`) or a cloud streaming STT with Hindi support
- LLM: Claude (`claude-sonnet-5-5` for speed, structured JSON output) with a prompt holding Indian scam patterns
- DSP: Python (`numpy`, `librosa`, `scipy`) small FastAPI service, or WebAudio in-browser if time is short
- No accounts, no stored audio by default (privacy is a likely constraint)

### 4b. Delivery channel: chat bot first, web app for live mode

Users already know how to send a voice note, so a chat bot needs no install and no new UI to learn.

| | Telegram bot | WhatsApp |
|---|---|---|
| Setup | 5 min (BotFather + `python-telegram-bot`) | Twilio sandbox ~30 min, or Meta Cloud API test number |
| Voice notes | ✅ `.ogg` opus, download via `getFile` | ✅ via media URL |
| Screenshots / screen recordings | ✅ | ✅ |
| Forwarded scammer messages | ✅ | ✅ (most Indian scams arrive on WhatsApp) |
| Who uses it in India | Younger, techier users | **Everyone, incl. elderly parents** (the real victims) |
| Live call audio / screen share | ❌ bots can't join calls or receive streams | ❌ same |

**Plan:** a channel-agnostic core (`analyze(text | audio | image) -> verdict`) with thin adapters.
Telegram first because it's fastest; add the WhatsApp sandbox adapter if time allows, since it's the stronger pitch.

**The "live" catch:** while the victim is on a call, their phone's mic is busy, so they usually **can't record a voice note
during an active call**. Bots also can't receive screen shares. The bot covers these cases:
- forwarding the **scammer's own voice notes, videos and messages** (very common on WhatsApp)
- a **screenshot** of the "officer" video call, the fake ID card or the arrest warrant
- a **family member** recording the speakerphone on a second phone
- asking "I just got this call, they said X" by **text or voice note right after the call**, before paying

**Telegram screen share?** Telegram *users* can screen-share in calls, but the **Bot API has no call support**. Receiving
it would need a "userbot" (a real Telegram account driven by Telethon/Pyrogram plus `pytgcalls` in a group video chat): flaky,
against Telegram's terms, and risky to demo. Also, on the same phone a Telegram call and a WhatsApp call can't run together
(one goes on hold), and Android blocks capturing VoIP call audio in screen recordings. Result: at best a silent video, only
from a second phone. Not worth hackathon hours.

**Ways to get live call audio:**

| Method | Works for | Effort | Notes |
|---|---|---|---|
| **Merge a bot number into the call** (a 3-way conference call) | Normal phone calls, any phone, no app | Medium | Twilio/Plivo/Exotel number → Media Streams websocket → STT → LLM. Verdict sent back as SMS/Telegram/WhatsApp, which shows as a notification during the call. Indian Twilio numbers need KYC, so use Exotel/Plivo or a foreign number for the demo |
| **Speakerphone + second device** running the web app | Phone *and* WhatsApp/video calls | Low | Most reliable. Family member's phone or a laptop |
| Same phone, app records the mic on speaker | — | High | Android 10+ silences other apps during calls; iOS blocks it. Don't |
| Native dialer / call-recording app | — | Very high | Call audio capture is system-only (`CAPTURE_AUDIO_OUTPUT`). Don't |
| Screen share / screen record | — | — | Call audio is excluded (see above) |

The **merge-call** option is the most impressive for regular calls: the victim taps "Add call", dials the Fraud Shield number
and taps "Merge". Our side stays silent, so the scammer hears nothing. Each operator's conference support varies, so test it on a real SIM early.

#### Merge-call runbook (≈2.5 h, Twilio + mini PC)

```
Victim phone ──(Add call + Merge)──► Twilio number ──<Start><Stream>──► wss://<tunnel>/media  (mini PC)
                                                                          │ μ-law 8 kHz frames
                                                                          ▼
                                                              Deepgram streaming STT (hi/en)
                                                                          ▼
                                                              Claude scam classifier (every ~10 s)
                                                                          ▼
                                                              Telegram bot → message to victim
```

1. **Twilio (15 min):** sign up, take the free trial number, voice webhook → `https://<tunnel>/voice`, which returns:
   `<Response><Start><Stream url="wss://<tunnel>/media"/></Start><Pause length="600"/></Response>`
   - Trial plays a "press any key" message. That's fine: the victim hears it on the new leg **before** tapping Merge,
     so the scammer never hears it. Trial calls are capped at 10 minutes; upgrade (~$20) if that's a problem.
2. **Mini PC (15 min):** FastAPI + `websockets`, exposed with `cloudflared tunnel --url http://localhost:8000`
   (or ngrok). It gives a public https/wss URL with no port forwarding.
3. **STT (30 min):** Deepgram live websocket with `encoding=mulaw&sample_rate=8000`, Hindi/English. Twilio's audio is
   forwarded as-is, with no resampling. The free credit is enough for the whole event.
4. **Classifier (30 min):** reuse the §4 prompt on a rolling transcript and send the verdict when it changes.
5. **Verdict out (15 min):** Telegram bot `sendMessage` to the victim's chat (link the chat ID via `/start`, map caller
   number → chat). **Not SMS:** Twilio trial SMS goes only to verified numbers, and Indian DLT rules block it anyway.
6. **Test on real SIMs (45 min):** Indian SIM → US Twilio number is an **ISD call**. Check that the demo SIM has ISD
   enabled and that "Add call / Merge" works on that operator.

**Fallback if ISD or merge fails:** a spare Android phone with an Indian SIM set to auto-answer, its audio out cabled
into the mini PC. The victim merges that number instead. Same pipeline from step 3, fed from ALSA instead of Twilio.

**WhatsApp-call equivalent:** a WhatsApp *bot* can't be added to a call. The Business Calling API is 1:1 only (Meta lists
calling as unsupported in groups) and needs a business-verified number on the 2,000+ messaging tier, which isn't possible in a day.
Unofficial libraries (Baileys, whatsapp-web.js) don't do calls and get numbers banned. **Hack that works:** a spare phone
with a normal WhatsApp account ("Fraud Shield") joins the victim's group call, and its audio is cabled into the mini PC, feeding
the same pipeline as the Android fallback above. Answering takes a tap (or Tasker/AutoInput on the spare phone).
**Laptop-only variant (no mini PC, no cable):** link the Fraud Shield account to **WhatsApp Desktop on the Mac** and answer
the group call there. Route the call audio into the pipeline with **BlackHole** (`brew install blackhole-2ch` plus a
Multi-Output Device in Audio MIDI Setup, so we can still hear it). Bluetooth is a dead end on macOS: a Mac can't act as a
call headset (HFP) or speaker (A2DP sink) for a phone.

For true live analysis, use the web app in §4 on a second device (laptop or another phone on speaker). On desktop,
screen share works via `getDisplayMedia`. Mobile browsers mostly don't support it, so don't promise live screen
share on phones.

---

## 5. UX rules (non-negotiable)

- **One screen, one big button**: "Is this call safe?" Nothing to configure mid-crisis.
- Language toggle visible: **हिन्दी / English** (plus one regional language if time allows).
- Verdict in **≤ 12 words**: "This looks like a scam. Real police never arrest on video calls."
- Always show **what to do next**, never just a score:
  1. Don't pay, don't share OTP, don't install apps or share your screen.
  2. Hang up. It's OK to be rude.
  3. Call back on the official number (show it).
  4. Report: **1930** (National Cyber Crime Helpline), **cybercrime.gov.in**, **Chakshu on sancharsaathi.gov.in** for fraud calls/SMS.
  5. Tell a family member (one-tap call to a pre-saved contact).
- Calm tone, large fonts, high contrast, voice read-out of the verdict (TTS) for low-literacy users.
- Works without login. Optional "trusted contact + family safe word" setup done *before* any scam.

---

## 6. Demo script (≈3 min)

1. **Setup (20 s):** "Meet Sharma-ji, 68. His phone rings: a video call from 'CBI'."
2. **Attack (40 s):** a teammate plays the officer through the voice-mod + virtual-camera rig: "Your Aadhaar is linked to
   money laundering. You're under digital arrest. Don't disconnect, don't tell your family."
3. **Defence (60 s):** Sharma-ji taps the button. The meter goes 🔴, the card says "Ask him to turn his head sideways."
   The fake face glitches on screen. Card: "Hang up. Real CBI never does this. Call 1930."
4. **Why it works (40 s):** we target the *script* (doesn't depend on the deepfake quality) plus *active challenges*
   (exploit how real-time fakes fail), not a fragile detector.
5. **Close (20 s):** privacy (nothing stored), languages, next steps.

---

### Solo setup (one person, phone + laptop, 3 numbers)

| Role | Runs on | Number |
|---|---|---|
| Scammer (AI "CBI officer") | Twilio **outbound** call to my phone, `<Play>` a pre-recorded voice-modded script | Twilio trial number (my number verified) |
| Victim | My phone | My SIM |
| Fraud Shield (phone call) | Victim merges the **same Twilio number** (inbound leg → `<Stream>`); route by call direction | Twilio trial number |
| Fraud Shield (WhatsApp) | WhatsApp Desktop on laptop + BlackHole | Arranged number |
| Fraud Shield (fallback) | Laptop mic / Mini App listening to the phone on speaker | — |

A live WhatsApp scam call needs a **third** WhatsApp account for the scammer. Solo, that means either a third number or
showing the WhatsApp path as a short pre-recorded clip. The live stage demo uses the phone-call path.

---

## 7. Timeline (adjust to the actual event length)

| Phase | Time | Output |
|---|---|---|
| Brief + decide track | 0:00–0:30 | 1-line problem, chosen track, demo script |
| Skeleton | 0:30–2:00 | Web UI with button, mic capture, STT working end-to-end |
| Brain | 2:00–4:00 | LLM scam classifier with JSON verdict and 15–20 test transcripts (Hindi + English) |
| Challenges + actions | 4:00–5:30 | Challenge cards, action panel, helpline links, TTS read-out |
| DSP hint | 5:30–7:00 | Feature extraction and the synthetic-voice hint (**cut first if behind**) |
| Red-team rig | 7:00–8:00 | Voice mod + virtual camera for the live demo |
| Polish + rehearse | last 1.5 h | Hindi copy review, 3 rehearsals, backup demo video recorded |

**Cut order if behind:** DSP hint → regional language → TTS read-out. **Never cut:** the button, the verdict, the next steps.

---

## 8. Prep checklist (before kickoff)

- [ ] API keys working: Anthropic, STT provider; test one call each
- [ ] Laptop: Python 3.11+, Node, ffmpeg, `whisper.cpp` model downloaded (offline fallback)
- [ ] OBS (macOS virtual camera) / v4l2loopback (Linux) installed and tested with Zoom/Meet
- [ ] Notes on Indian scam types: digital arrest, FedEx/courier parcel, TRAI SIM block, electricity bill disconnection,
      KYC update, "wrong UPI transfer, please return", task/investment, voice-clone family emergency
- [ ] Helpline facts verified: 1930, cybercrime.gov.in, Sancharsaathi Chakshu, RBI: banks never ask for OTP
- [ ] Phone for the demo, speakerphone tested in a noisy room
- [ ] Backup: screen recording of a working run

---

## 9. Risks

| Risk | Mitigation |
|---|---|
| Brief isn't about voice/video at all | §3 table; the LLM + UX core transfers to any channel |
| STT bad on Hinglish over speakerphone | Test early; let the user type or paste as a fallback |
| False "scam" on a real bank call | Phrase as "warning signs", always recommend calling back on the official number (safe either way) |
| Live demo fails | Pre-recorded backup video, scripted transcript mode |
| "Pre-built project" accusation | Fresh repo, commits from kickoff onward, no TuxVoice code copied |
