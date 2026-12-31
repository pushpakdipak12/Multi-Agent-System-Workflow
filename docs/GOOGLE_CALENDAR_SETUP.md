# Linking a clinic's Google Calendar

Once linked:

- Every confirmed booking shows up on the clinic's calendar, moves when the booking moves, and
  disappears when it is cancelled.
- Anything busy on that calendar (a staff meeting, a doctor's leave, "clinic closed") blocks those
  times, so the agent never offers them. An event that names a doctor by surname ("Dr Patil leave")
  blocks only that doctor; any other busy event blocks everyone. Events marked **Free** don't block.
- If someone puts a busy event on top of a booking that already exists, nothing is cancelled. The
  dashboard lists it under Google Calendar as a clash for staff to sort out.
- The calendar is read every 2 minutes (`GCAL_SYNC_SECONDS`) and again just before times are
  offered for a day, and a booking made in chat is written to it straight away.

It uses a **service account**: a robot Google account that belongs to the app. The clinic shares
its calendar with the robot's email, the way you'd share it with a receptionist. No clinic
password, no Google sign-in screen and no app review are involved, which is why it suits a small
clinic. It's free: Google doesn't charge for the Calendar API on the standard tier, and the limits
(600 requests a minute per user) are far above what one clinic needs
([quotas](https://developers.google.com/workspace/calendar/api/guides/quotas)).

These steps are for you to do, in your own Google account. I haven't created anything.

## 1. Make the robot account (Google Cloud, once)

1. Go to console.cloud.google.com and create a project, for example "clinic-agent". No billing
   account is needed.
2. In **APIs & Services > Library**, search for **Google Calendar API** and click **Enable**.
3. In **IAM & Admin > Service accounts**, click **Create service account**. Name it
   "clinic-agent". Skip the optional role and user steps.
4. Open the new service account, go to **Keys > Add key > Create new key > JSON**. A file
   downloads. It is a password: never commit it to GitHub, email it, or paste it in a chat.
5. Copy the service account's email. It looks like
   `clinic-agent@your-project.iam.gserviceaccount.com`.

If Google says key creation is turned off, the Google account belongs to an organisation that
blocks keys. Use a personal Google account for the project instead.

## 2. Share the clinic's calendar with it (the clinic does this)

1. In Google Calendar on a computer, under **My calendars**, open the clinic's calendar's menu
   (three dots) > **Settings and sharing**.
2. Under **Shared with**, add the service account's email and pick
   **Make changes (see private events as free/busy)**. Private events still block their times,
   and the robot doesn't see what they are.
3. Further down, under **Integrate calendar**, copy the **Calendar ID**.

A separate calendar just for the clinic ("Hasya Dental appointments") works best: staff add
leave and meetings there, and bookings appear there. If the clinic uses a Google Workspace
account, its admin may not allow sharing with addresses outside the organisation; the sharing
screen will say so.
([Google's help on sharing a calendar](https://support.google.com/calendar/answer/37082))

## 3. Tell the app

On your computer (PowerShell):

```powershell
$env:GCAL_CALENDARS="hasya-dental:the-calendar-id@group.calendar.google.com"
$env:GCAL_SERVICE_ACCOUNT_FILE="C:\path\to\the-key.json"
uvicorn app.api:app
```

On Render, there's no file to point at, so paste the whole JSON as a secret environment variable
`GCAL_SERVICE_ACCOUNT_JSON` instead, and set `GCAL_CALENDARS`. More than one clinic:
`GCAL_CALENDARS="hasya-dental:id1,tvacha-skin:id2"`.

Then open the dashboard and press **Sync now** under Google Calendar. It should show the time of
the last read and write. An error there usually means the calendar wasn't shared with the
service account's email, or the Calendar ID has a typo.

## What goes on the event

The service and the patient's first name and initial ("Teeth cleaning: Asha P."), the doctor,
the booking number, and the phone number with all but the last four digits hidden. Set
`GCAL_SHOW_PHONE=1` if the clinic wants the full number on the calendar. Change bookings in the
assistant or the dashboard, not by dragging the event, or the two will disagree.

## Turning it off

Remove `GCAL_CALENDARS` (or that clinic from it). On its next run the scheduler opens every slot
the calendar had blocked, and the events already on the calendar stay there as a record.
