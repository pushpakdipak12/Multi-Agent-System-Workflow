# The 2-minute demo video

A screen recording with your voice over it. Record it with any free screen recorder
(OBS Studio works on Windows, Mac and Linux) at 1080p. Everything on screen is fictional:
the demo clinics, doctors and 90000... phone numbers.

**Before you record**

1. Start the app: `docker compose up --build`, or your Render URL.
2. Put the browser on the left with two tabs: `/chat` and `/owner` (type the owner token once).
3. Put a terminal on the right for `python -m scripts.demo --pause 4`, or type the messages
   in `/chat` yourself, which looks more natural.
4. Hide anything private: your API keys, `.env`, other browser tabs and notifications.

| Time | On screen | What you say |
|---|---|---|
| 0:00–0:10 | The architecture diagram (README) | "Small clinics in Sangli and Kolhapur miss calls all day. This agent books, moves and cancels appointments in a chat, in English, Hindi and Marathi." |
| 0:10–0:35 | `/chat`: "Kal shaam ko daant saaf karwana hai", pick option 2, give a name, "haan, confirm" | "A supervisor reads each message and hands it to a specialist agent. The booking agent can only hold a time it actually showed, and it asks before confirming. The database makes double booking impossible, even with 20 patients at once." |
| 0:35–0:50 | Mid-booking, ask "how much is the consultation?" | "A question in the middle goes to the FAQ agent, which answers only from the clinic's own text and shows its source, then returns to the booking where it left off." |
| 0:50–1:10 | "my kid knocked out a tooth just now!!", then the `/owner` tab shows it at the top in red | "Emergencies skip the bot: the patient is told to call or dial 108, and the chat goes to the top of the clinic's dashboard in red. Medical questions are never answered by the bot, and every reply is checked for medicine names and doses before it goes out." |
| 1:10–1:20 | Reply to the handoff from the dashboard | "Staff answer from here, the reply shows up in the patient's chat, and the chat goes back to the agent." |
| 1:20–1:35 | Dashboard: today's appointments, no-show rate, the reminder call list | "The owner sees today's appointments, no-shows over the last 30 days, and a call list of patients to remind the day before, with the message ready in their language." |
| 1:35–1:55 | The accuracy table on the dashboard, then the GitHub Actions run | "Every change runs against 103 labelled chats and 72 safety messages. Routing, tool calls, booking success and FAQ grounding are scored, and the build fails if anything drops. The held-out sets are the honest numbers." |
| 1:55–2:00 | The repo or your contact | "Built with LangGraph, FastAPI, Postgres and Qdrant, on free tiers. Code on GitHub." |

**Say only what's true on the day you record.** Read the accuracy numbers off the dashboard,
and say which model produced them. If you show the scripted stand-in's numbers, call them that.
Don't say it's used by a real clinic until one is using it.

Posting the video (YouTube, LinkedIn) is your call, under your own account.
