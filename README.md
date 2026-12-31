<div align="center">

# 🏥 ClinicFlow

### A multi-agent AI receptionist that books, moves and cancels clinic appointments in English, Hindi and Marathi

[![tests and eval gate](https://github.com/pushpakdipak12/Multi-Agent-System-Workflow/actions/workflows/ci.yml/badge.svg)](https://github.com/pushpakdipak12/Multi-Agent-System-Workflow/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11--3.13-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-multi--agent-1C3C3C?logo=langchain&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)
![Qdrant](https://img.shields.io/badge/Qdrant-RAG-DC244C)
![Groq](https://img.shields.io/badge/Groq-gpt--oss--120b-F55036)
![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)
![Tests](https://img.shields.io/badge/tests-402%20passing-2EA44F)

</div>

A patient types *"Kal shaam ko daant saaf karwana hai"* ("I need a cleaning tomorrow evening") and ClinicFlow
finds tomorrow evening's free times, holds one, and books it only after the patient says yes. A supervisor agent routes every message
to a specialist agent, every booking goes through a database that can't double-book, and every
emergency reaches clinic staff, with an eval suite in CI that fails the build if any score drops.

---

## ✨ What it does

| Feature | What it does |
|---|---|
| 💬 **Books like a receptionist** | Search, hold, confirm, move and cancel appointments in natural chat, in English, Hindi, Marathi and Hinglish, in Latin or Devanagari script |
| 🧭 **Supervisor + specialist agents** | A LangGraph supervisor routes each message to the booking, manage-booking, FAQ (RAG) or human-handoff agent |
| 📚 **Grounded answers** | Fees, timings and policies come from the clinic's own text in Qdrant, with a citation, or the agent says it doesn't know |
| 🚨 **Emergency detection** | Rules in 3 languages plus a model second look; urgent messages get "call 108" and jump to the top of the staff dashboard |
| 🙋 **Human in the loop** | Medical questions, complaints and "I want a person" pause the chat with `interrupt()` until staff reply from the dashboard |
| 📊 **Owner dashboard** | Today's visits, no-shows, open handoffs, a reminder call list, web chats and a live Evaluation tab |
| 🏢 **Multi-tenant** | One deployment serves many clinics; `clinic_id` is on every row, every tool call and every vector search |
| 📆 **Google Calendar sync** | Optional two-way sync: bookings become events, busy events block slots |

## 🏗️ Architecture

<p align="center">
  <img src="docs/architecture.svg" alt="ClinicFlow architecture: patient web chat and staff dashboard on a FastAPI app with a safety check, a LangGraph supervisor and five agents, output guards, a booking service on PostgreSQL, Qdrant for FAQ search, Groq as the LLM, a background scheduler, Google Calendar sync and LangSmith tracing" width="100%">
</p>

### One booking, end to end

```mermaid
sequenceDiagram
    autonumber
    actor P as 🧑 Patient
    participant G as 🛡️ Gateway + safety check
    participant S as 🧭 Supervisor
    participant B as 📅 Booking agent
    participant DB as 🐘 PostgreSQL
    P->>G: "Kal shaam ko daant saaf karwana hai"
    G->>S: not urgent, not medical advice
    S->>B: route = booking
    B->>DB: find_free_slots(cleaning, tomorrow, after 17:00)
    DB-->>B: free times
    B-->>P: 1. 5:15 PM  2. 5:30 PM  3. 6:00 PM
    P->>B: "option 2", then their name
    B->>DB: hold_slot (row lock, 5-minute hold)
    B-->>P: Shall I confirm 5:30 PM tomorrow?
    P->>B: "haan, confirm"
    B->>DB: confirm_booking (only after the patient's own yes)
    B-->>P: ✅ Booked (claims check: the tool really did it)
    Note over G,B: every turn: safety check, then supervisor, state checkpointed
```

## 🧠 Engineering highlights

- 🔒 **No double booking, by design.** Holds lock the slot rows (`SELECT … FOR UPDATE`), a `CHECK` constraint ties each slot to one booking, and tests fire 20 threads at the same slot on SQLite and Postgres: exactly one wins.
- 🧱 **Guards in code, not in the prompt.** The model can only hold a time the search returned, can't touch another clinic or patient, and can't confirm or cancel without the patient's own yes in their last message.
- 🕵️ **Claims checker.** A reply that says *booked*, *moved* or *cancelled* (in any of the languages) without the tool having done it is replaced with the truth. It came from a real-model eval failure.
- 🩺 **No medical advice.** Replies that name a medicine or a dose are blocked and the chat goes to staff.
- 🗓️ **Dates done in code.** The patient's own words ("Saturday", "kal", "parso") decide the day, so the model never does calendar maths.
- ♻️ **Resumable chats.** LangGraph checkpoints on Postgres keep each clinic + phone conversation, including a paused handoff, across restarts.
- 🔐 **Privacy and abuse limits.** Phone numbers masked in every log and trace, 30 messages per 10 minutes per number (emergencies always pass), and a production mode that locks the demo routes.
- ⏱️ **Free-tier friendly.** A token pacer keeps calls under Groq's per-minute limit, waits out 429s and stops cleanly at daily limits.

## 📈 Results

**Real model:** Groq `openai/gpt-oss-120b` (free plan), on held-out sets written before the run, 30 Dec 2026.

| Test set | Metric | Score |
|---|---|---|
| 16 held-out chats (heldout_v4), first run | Task success (checked in the database) | **15 / 16** |
| | Right agent chosen | **16 / 16** |
| | Right tools called | **16 / 16** |
| | Handoffs to staff caught | **4 / 4** |
| 16 held-out safety messages (safety_v3) | Emergencies caught | **7 / 7** |
| | False alarms | **0 / 5** |
| heldout_v4 after fixing the first run's failures | Task success | **16 / 16** |

**Engineering checks** (no LLM, run in CI on every push):

- ✅ **277 tests on SQLite, 402 with Postgres**, including the concurrency and restart tests
- 🧪 **157 labelled chats and 114 safety messages** in 5 languages, scored on **25 metrics** (task success, tool arguments, FAQ grounding, handoff precision and recall, p95 latency, cost per chat) with 95% Wilson ranges
- 🚦 **Eval gate** in GitHub Actions fails the build when any score drops below the saved baseline
- 🔬 Sets are labelled *held out*, *partly seen* or *tuned*, and their scores are never mixed. The newest held-out set (heldout_v7) scores 14/16 with the scripted stand-in.

> The second real-model run of heldout_v4 is "partly seen", because its first-run failures were fixed in between. Full numbers and every run are in [docs/DETAILS.md](docs/DETAILS.md).

## 🛠️ Tech stack

| Layer | Tools |
|---|---|
| Agents | LangGraph (supervisor, `Command`, `interrupt()`, checkpointer), LangChain Core |
| LLM | Groq `gpt-oss-120b`, Gemini, or a rule-based stand-in for tests |
| Retrieval | Qdrant, fastembed multilingual embeddings + keyword matching |
| Backend | FastAPI, SQLAlchemy 2, PostgreSQL (SQLite for local dev) |
| Observability | LangSmith traces, own eval harness and dashboard |
| Ops | Docker, docker compose, GitHub Actions, Render + Neon deploy guide |

## 🚀 Quick start

**Windows PowerShell**, local SQLite, no setup:

```powershell
py -3.12 -m venv .venv; .venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env        # add GROQ_API_KEY for the real model; without it a scripted stand-in runs
python -m scripts.seed_demo   # two fictional demo clinics
uvicorn app.api:app --port 8010
```

Open **http://127.0.0.1:8010/chat** to chat as a patient and **http://127.0.0.1:8010/owner** for the clinic dashboard. The app reads `.env` by itself.

**Docker**, app + Postgres:

```bash
docker compose up --build     # app on http://localhost:8000, Postgres on localhost:5433
```

**Tests and evals:**

```bash
pytest                                              # SQLite
python -m scripts.eval_all                          # all eval sets, scripted stand-in
python -m scripts.eval_all --trust "held out"       # with LLM_PROVIDER=groq for real-model numbers
python -m scripts.eval_gate                         # fails if any score dropped
```

## 📁 Project layout

```
app/
  agent/      supervisor, agents, tools, safety, claims check, RAG, memory, pacing
  booking/    slot engine and booking service (locks, holds, rules)
  evals/      metrics, grounding check, LangSmith experiments
  gcal/       Google Calendar sync
  web/        patient chat and owner dashboard pages
  api.py      FastAPI routes
data/         demo clinics, FAQ text, labelled eval sets, saved eval runs
scripts/      seed, eval, gate, demo, scheduler
tests/        unit, concurrency, restart, safety and API tests
docs/         architecture, details, deploy, calendar setup, demo script
```

## 📚 Docs

- [docs/DETAILS.md](docs/DETAILS.md): how every part works, all eval runs, schema and tools
- [docs/DEPLOY.md](docs/DEPLOY.md): free deploy on Render + Neon
- [docs/GOOGLE_CALENDAR_SETUP.md](docs/GOOGLE_CALENDAR_SETUP.md): calendar sync setup
- [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md): 2-minute demo walkthrough

---

<sub>⚠️ Portfolio project. All clinics, doctors, patients and prices are fictional, and it is not a medical device.</sub>
