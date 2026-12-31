# Connect the agent to WhatsApp with the Twilio sandbox (Windows)

This puts the clinic agent on a real WhatsApp chat on your own phone, using Twilio's free
WhatsApp sandbox. There's no Meta app, no verify token and no Meta business account.
It takes about 20 minutes. Twilio renames its menus now and then, so if a name below
doesn't match, look for the nearest one.

Read "Limits and costs" before going past testing.

## How it fits together

```
your phone --WhatsApp--> Twilio sandbox (+1 415 523 8886) --POST, signed--> ngrok / cloudflared
   --> your laptop: uvicorn on port 8010 --> /webhook/whatsapp --> the agent
the agent's reply --> Twilio REST API (Messages.json) --> your phone
```

Twilio still needs a **public https URL** that reaches your laptop, like Meta did. The
difference is that Twilio doesn't do Meta's verify handshake: it just posts each message,
and the app checks Twilio's signature (`X-Twilio-Signature`) with your Auth Token.

## 1. Try it without Twilio first

In the `clinic-agent` folder, with the venv active:

```powershell
python -m scripts.simulate_whatsapp
```

This posts Twilio-shaped, signed messages through the real webhook code and prints what
would go out. Type `I want teeth cleaning tomorrow evening`, then `2`, your name, then `1`
to confirm. If that works, the rest is only Twilio setup.

## 2. Make a Twilio account and open the sandbox

1. Sign up at https://www.twilio.com/try-twilio (a free trial account is enough; it
   comes with trial credit). Verify your email and your phone number.
2. On the Console home page, copy the **Account SID** (starts with `AC`) and the
   **Auth Token** (click to show it). Keep them out of chats, screenshots and Git: they go
   only in your `.env`.
3. Open the WhatsApp sandbox. In the Console, search for "WhatsApp sandbox", or go to
   **Messaging > Try it out > Send a WhatsApp message**. Twilio's docs call the page
   "Try out WhatsApp" in the new Console and "Try WhatsApp" in the legacy one. Accept the
   terms and click Confirm if asked.
4. The page shows the sandbox number **+1 415 523 8886** and a join phrase like
   `join something-word`. From your phone's WhatsApp, send that exact phrase to
   +1 415 523 8886. The sandbox answers that you've joined.
   - Each phone that will chat (patient, owner) has to join separately.
   - A join lasts **3 days**. After that, send the join phrase again.

## 3. Give your laptop a public address

### Option A (main): ngrok

1. Make a free account at https://ngrok.com and copy your authtoken from its dashboard.
2. Install and log in, in PowerShell:

```powershell
winget install --id Ngrok.Ngrok
ngrok config add-authtoken <your ngrok authtoken>
```

3. Start the tunnel to the app's port (8010 on your laptop):

```powershell
ngrok http 8010
```

It shows a **Forwarding** line like `https://abcd-1234.ngrok-free.app -> http://localhost:8010`.
Leave this window open. On the free plan ngrok gives you one fixed dev domain, so the URL
usually stays the same between runs; if it changes, update it in step 6.

### Option B: cloudflared (no account)

```powershell
winget install --id Cloudflare.cloudflared
cloudflared tunnel --url http://localhost:8010
```

It prints `https://something-random.trycloudflare.com`. The name changes every run. On
Dec 30 new trycloudflare names didn't resolve on your laptop's DNS for a while (NXDOMAIN);
Twilio's servers use their own DNS, so the tunnel can still work for Twilio, but your own
health check in step 5 may fail until it resolves. If that happens, use ngrok.

## 4. Fill in `.env` and start the server

Add these lines to `.env` in the `clinic-agent` folder (the app reads `.env` by itself):

```
TWILIO_ACCOUNT_SID=AC...                       # from step 2.2
TWILIO_AUTH_TOKEN=...                          # from step 2.2
TWILIO_WHATSAPP_NUMBERS=+14155238886=hasya-dental
TWILIO_PUBLIC_URL=https://abcd-1234.ngrok-free.app    # your tunnel URL from step 3, no path
WA_OWNER_NUMBERS=hasya-dental:+91XXXXXXXXXX    # optional: the owner's phone, which must join the sandbox too
```

- `TWILIO_WHATSAPP_NUMBERS` says which clinic the sandbox number is. The sandbox is one
  number, so it can be one clinic at a time; to try the skin clinic, change it to
  `=tvacha-skin`. (`TWILIO_DEFAULT_CLINIC=hasya-dental` instead sends any number that isn't
  listed to that clinic.)
- `TWILIO_PUBLIC_URL` is what the app uses to check Twilio's signature, because behind a
  tunnel the app sees `http://localhost:8010`, not the URL Twilio called. The app also tries
  the tunnel's forwarded headers, so it usually works without it, but setting it removes a
  common cause of "bad signature". Change it whenever the tunnel URL changes.

Then start the server in a second PowerShell window, venv active:

```powershell
uvicorn app.api:app --port 8010
```

If Postgres in Docker is your database, start it first (`docker compose up -d postgres`;
your compose file maps it to port 5433).

## 5. Check the tunnel reaches the app

Before pasting anything into Twilio, open these in a browser (or PowerShell):

```powershell
curl.exe https://abcd-1234.ngrok-free.app/health
curl.exe https://abcd-1234.ngrok-free.app/webhook/whatsapp
```

The first should answer with the health JSON and the second with
`"Twilio posts WhatsApp messages here (POST)..."`. The uvicorn window should show both
GET lines. If they don't arrive, fix the tunnel first: Twilio won't get through either.

(ngrok's free plan shows a warning page to browsers; that's fine, Twilio isn't affected.
curl doesn't get the page.)

## 6. Paste the webhook URL into Twilio

1. On the sandbox page, open **Sandbox settings** (Twilio's docs: Sandbox settings >
   Sandbox configuration).
2. **When a message comes in**: `https://abcd-1234.ngrok-free.app/webhook/whatsapp`,
   method **POST**.
3. Leave **Status callback URL** empty.
4. Save.

## 7. Chat

From your phone, send "hi" to +1 415 523 8886. Then try:

- `I want teeth cleaning tomorrow evening` (a numbered list of times; reply `2`)
- your name, then `1` (or `Confirm`) at "1. Confirm / 2. Other times"
- `cancel my appointment`, then `2` to keep it or `1` / `Yes, cancel`
- `which painkiller should I take?` (a handoff: the owner's phone gets an alert if it
  wrote to the sandbox in the last 24 hours, and answers with `#<number> their reply`; you
  can also answer from http://127.0.0.1:8010/owner)

The sandbox shows buttons as numbered text. A typed `1`, `2`, or the button's words count
as a tap, for the next message only.

### If nothing comes back

Look at the uvicorn window first: a POST line means Twilio reached you.

| You see | Fix |
|---|---|
| no POST line at all | the URL in step 6 is wrong, the tunnel is down, or the tunnel URL changed; redo step 5 |
| `POST /webhook/whatsapp 403` | bad signature: `TWILIO_AUTH_TOKEN` is wrong or has a space, or `TWILIO_PUBLIC_URL` isn't the tunnel URL Twilio calls |
| `message to unknown number ... ignored` | `TWILIO_WHATSAPP_NUMBERS` doesn't list `+14155238886` |
| `[dry run] would send` | `TWILIO_ACCOUNT_SID` or `TWILIO_AUTH_TOKEN` isn't set, or `WA_DRY_RUN=1` |
| `Twilio API 401` | Account SID or Auth Token is wrong |
| `Twilio API 400 (error 63015)` in Twilio's Monitor > Logs | that phone hasn't joined the sandbox (or the 3 days ran out): send the join phrase again |
| reply arrives slowly when two go out | the sandbox sends one message every 3 seconds; the app waits that long between them |

Twilio's Console has **Monitor > Logs > Messaging** (and the Debugger) with the reason for
any failed message.

## Optional: real buttons instead of numbered text

Twilio sends WhatsApp buttons through a **content template** of type quick reply. You
can make one in the Console under **Messaging > Content Template Builder**:

- Type: **Quick reply**. Body: `{{1}}`. Two buttons: title `{{2}}` with id `{{4}}`, and
  title `{{3}}` with id `{{5}}`. Give each variable a sample value.
- Copy its SID (starts with `HX`) into `.env` as `TWILIO_BUTTONS_CONTENT_SID=HX...`.

The app then fills in the body, button titles and ids for Confirm / Other times and
Yes, cancel / Keep it. Twilio allows variables in button titles only inside the 24-hour
window, which is when these are sent. I couldn't check whether the sandbox accepts your own
content templates; if Twilio refuses one, the app sends the numbered text instead, so
nothing breaks. Try it with `python -m scripts.simulate_whatsapp --buttons` first.

## Reminders and staff alerts outside the 24-hour window

WhatsApp's rule is the same through Twilio: a patient message opens a 24-hour window for
free-form messages. Outside it only an approved template can be sent.

- Inside the window, reminders go out with Confirm / Cancel (numbered text, or the
  quick-reply template above).
- Outside it, set `TWILIO_REMINDER_CONTENT_SID` to an approved template whose variables are
  1 first name, 2 service, 3 doctor, 4 clinic, 5 when, 6 booking id. If it has quick-reply
  buttons, give them ids `remind_confirm:{{6}}` and `remind_cancel:{{6}}` (plain
  `remind_confirm` / `remind_cancel` also work: the app uses the patient's next visit).
- Staff alerts outside the owner's window use `TWILIO_OWNER_ALERT_CONTENT_SID`, with
  variables 1 handoff id, 2 kind, 3 handoff id again. The README's phase 5 section has
  wording for both.
- With no template set, those reminders are skipped and the dashboard shows why. **The
  sandbox doesn't allow your own templates**, so on the sandbox only in-window reminders go out.

## Limits and costs

From Twilio's sandbox and messaging docs as read on 31 Dec 2026 (they change, so check):

- The sandbox is for testing only: one shared number with Twilio's name and logo, only
  phones that joined can be messaged, and it sends one message every 3 seconds.
- Sandbox messages are billed at standard WhatsApp API prices; trial accounts get some free
  messages in their trial credit. Watch the Console's billing page.
- Meta still charges per message on top of Twilio's fee for a real number, by the same
  24-hour window rules.

## Going from the sandbox to a real clinic

- Register the clinic's own WhatsApp sender in Twilio (Messaging > Senders > WhatsApp
  senders, WhatsApp Self Sign-up). That still links a Meta business account, but Twilio
  walks you through it; there's no webhook verify step.
- Add the new number to `TWILIO_WHATSAPP_NUMBERS` and point that sender's webhook at
  `/webhook/whatsapp`.
- Use an API key for sending if you like (`TWILIO_API_KEY_SID`, `TWILIO_API_KEY_SECRET`);
  `TWILIO_AUTH_TOKEN` is still needed to check the webhook signature.
- Host the server somewhere public with a fixed URL (docs/DEPLOY.md), not a tunnel, and
  never set `WA_ALLOW_UNSIGNED` there.
- Patients will send health details. Get the clinic's agreement on what is stored and for
  how long before any real patient uses it.
- Run the eval with a real model first.
