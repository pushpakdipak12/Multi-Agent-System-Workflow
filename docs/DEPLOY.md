# Deploying for free

The free setup: the app on **Render** (free web service, Docker), the database on **Neon**
(free Postgres). Both were checked on 28 Dec 2026; free plans change, so read their pages first.

- [Render free plan](https://render.com/docs/free): a free web service spins down after 15
  minutes with no requests and takes about a minute to wake up. You get 750 free instance hours
  a month per workspace, which covers one service running all month. Render's own free Postgres
  is deleted 30 days after you create it, which is why the database goes on Neon.
- [Neon free plan](https://neon.com/docs/introduction/free-plan): 1 GB of storage per project
  and 100 compute hours a month, with the database pausing after 5 minutes idle. That's plenty
  for a demo or one small clinic.

Every step below creates an account or changes a setting in your name, so you do them yourself.
Nothing here was created for you.

## 1. Try it on your computer first

```bash
docker compose up --build          # app + Postgres, seeded with the two fictional clinics
```

Open http://localhost:8000/owner (dashboard) and http://localhost:8000/chat (test chat).
Without `GROQ_API_KEY` in `.env` it runs the scripted stand-in.

## 2. The database (Neon)

1. Sign up at neon.com and create a project in the region nearest you (Singapore for India).
2. Copy the connection string. It looks like `postgresql://user:password@host/dbname?sslmode=require`.
   The app accepts it as it is.

## 3. The app (Render)

1. Push this folder to a GitHub repository. Keep it private if it will ever hold a real
   clinic's configuration; never commit `.env`.
2. On render.com choose **New > Blueprint**, pick the repository, and Render reads `render.yaml`.
3. Fill in the values it asks for: `DATABASE_URL` (from Neon) and `GROQ_API_KEY`. Render
   generates `OWNER_TOKEN`; copy it from the service's Environment page, as you'll type it on
   the dashboard.
4. The first deploy builds the Docker image, creates the tables and seeds the two demo clinics
   (`DEMO_SEED=1` only fills an empty database). Check `https://<your-app>.onrender.com/health`.

## 4. Keep it awake, and run the background jobs

A sleeping service doesn't run the scheduler (expired holds, calendar sync, the reminder call
list), and the first chat message after a sleep waits about a minute. To avoid both, use any
free website-ping service to send a POST to `https://<your-app>.onrender.com/api/owner/scheduler/run`
every 10 minutes with the header `X-Owner-Token: <your token>`. That runs the jobs and keeps the
service awake. One service awake all month uses about 744 of the 750 free hours, so don't run a
second free service in the same workspace.

## Demo or production

| Setting | Demo (fictional clinics) | A real clinic |
|---|---|---|
| `APP_MODE` | `demo` | `production` |
| Test chat page `/chat` | on, with a limit of `DEMO_CHAT_PER_HOUR` messages an hour for everyone | off (`ENABLE_TEST_CHAT=1` turns it on) |
| Raw booking API `/clinics/...` | open | needs the owner token |
| Owner pages | need `OWNER_TOKEN` if set | refuse to work until `OWNER_TOKEN` is set |
| `DEMO_SEED` | `1` | `0`, and load the clinic with `scripts/load_clinic.py` |

Before a real clinic goes live: run the eval with a real model ([DETAILS.md](DETAILS.md), phase 6), agree with
the clinic what patient data is stored and for how long, and move to paid plans that don't
sleep. Patients can't wait a minute for a cold start.

The web chat is the only patient channel, and it doesn't check that the person typing owns the
phone number they enter. That's fine for the demo; a real clinic would need a verified channel
first (an OTP by SMS, or a messaging app), which is why the chat is off in production mode.

## Limits of this setup

- **One process.** The scheduler and the flood limit live in the app's memory, so run one
  instance (the Dockerfile starts one worker). Two instances would still never double book or
  record a reminder twice (those are guarded in Postgres).
- **FAQ search** uses the built-in hashing embedder (`EMBEDDINGS=hash`) on the free tier, since
  the multilingual model needs more memory than a free instance has. Hindi and Marathi still
  work through the phrase list, but matching is weaker. With more memory, set `EMBEDDINGS=auto`.
- The FAQ index rebuilds itself from `data/faq/` after each restart, since the free disk is
  wiped. Chats, bookings and checkpoints are in Postgres and survive.
