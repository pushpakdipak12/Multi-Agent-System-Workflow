"""A small Google Calendar v3 client over httpx, plus an in-memory fake for tests and demos.

Auth is a service account: we sign a JWT with its private key and swap it for an access
token at Google's token endpoint (the standard server-to-server flow). The clinic shares
its calendar with the service account's email, so no clinic password or OAuth screen is
involved. Only the calendar.events scope is asked for.
"""
import time
from datetime import datetime

API = "https://www.googleapis.com/calendar/v3"
SCOPE = "https://www.googleapis.com/auth/calendar.events"


class CalendarError(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"Google Calendar {status}: {body[:300]}")
        self.status, self.body = status, body


class GoogleCalendarClient:
    def __init__(self, info: dict, http=None, timeout: float = 15.0):
        import httpx
        self.info = info
        self.http = http or httpx.Client(timeout=timeout)
        self._token, self._expires = None, 0.0

    def _access_token(self) -> str:
        if self._token and time.time() < self._expires - 60:
            return self._token
        from google.auth import crypt, jwt
        now = int(time.time())
        token_uri = self.info.get("token_uri", "https://oauth2.googleapis.com/token")
        signer = crypt.RSASigner.from_service_account_info(self.info)
        assertion = jwt.encode(signer, {"iss": self.info["client_email"], "scope": SCOPE, "aud": token_uri,
                                        "iat": now, "exp": now + 3600})
        if isinstance(assertion, bytes):
            assertion = assertion.decode()
        r = self.http.post(token_uri, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                            "assertion": assertion})
        if r.status_code >= 300:
            raise CalendarError(r.status_code, r.text)
        body = r.json()
        self._token, self._expires = body["access_token"], time.time() + int(body.get("expires_in", 3600))
        return self._token

    def _call(self, method: str, path: str, **kw):
        for attempt in range(3):
            r = self.http.request(method, API + path, headers={"Authorization": f"Bearer {self._access_token()}"}, **kw)
            if r.status_code in (429, 500, 502, 503) or (r.status_code == 403 and "ateLimit" in r.text):
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
                    continue
            if r.status_code >= 300:
                raise CalendarError(r.status_code, r.text)
            return r.json() if r.content else {}
        raise CalendarError(0, "unreachable")

    @staticmethod
    def _cal(calendar_id: str) -> str:
        from urllib.parse import quote
        return quote(calendar_id, safe="")

    def list_events(self, calendar_id: str, time_min: datetime, time_max: datetime) -> list[dict]:
        out, page = [], None
        while True:
            params = {"timeMin": time_min.isoformat() + "+05:30", "timeMax": time_max.isoformat() + "+05:30",
                      "singleEvents": "true", "orderBy": "startTime", "timeZone": "Asia/Kolkata",
                      "maxResults": "250", "showDeleted": "false"}
            if page:
                params["pageToken"] = page
            body = self._call("GET", f"/calendars/{self._cal(calendar_id)}/events", params=params)
            out += body.get("items", [])
            page = body.get("nextPageToken")
            if not page:
                return out

    def insert(self, calendar_id: str, event: dict) -> dict:
        return self._call("POST", f"/calendars/{self._cal(calendar_id)}/events", json=event)

    def update(self, calendar_id: str, event_id: str, event: dict) -> dict:
        return self._call("PUT", f"/calendars/{self._cal(calendar_id)}/events/{event_id}", json=event)

    def delete(self, calendar_id: str, event_id: str) -> None:
        self._call("DELETE", f"/calendars/{self._cal(calendar_id)}/events/{event_id}")


class FakeCalendarClient:
    """Behaves like Google for what the sync uses: ids are unique even after a delete (409),
    deleted events can be brought back with update, and list skips cancelled events."""

    def __init__(self):
        self.events: dict[tuple[str, str], dict] = {}
        self.calls: list[tuple] = []
        self.fail_next: list[CalendarError] = []

    def _maybe_fail(self):
        if self.fail_next:
            raise self.fail_next.pop(0)

    def add_busy(self, calendar_id: str, summary: str, start: datetime | str, end: datetime | str,
                 transparent: bool = False, event_id: str | None = None, all_day: bool = False) -> str:
        eid = event_id or f"staff{len(self.events) + 1}"
        if all_day:
            s, e = {"date": str(start)}, {"date": str(end)}
        else:
            s, e = {"dateTime": start.isoformat() + "+05:30"}, {"dateTime": end.isoformat() + "+05:30"}
        self.events[(calendar_id, eid)] = {"id": eid, "summary": summary, "start": s, "end": e, "status": "confirmed",
                                           "transparency": "transparent" if transparent else "opaque"}
        return eid

    def list_events(self, calendar_id, time_min, time_max):
        self.calls.append(("list", calendar_id))
        self._maybe_fail()
        return [dict(e) for (c, _), e in self.events.items() if c == calendar_id and e.get("status") != "cancelled"]

    def insert(self, calendar_id, event):
        self.calls.append(("insert", event["id"]))
        self._maybe_fail()
        if (calendar_id, event["id"]) in self.events:
            raise CalendarError(409, '{"error": {"message": "The requested identifier already exists."}}')
        self.events[(calendar_id, event["id"])] = {**event, "status": "confirmed"}
        return self.events[(calendar_id, event["id"])]

    def update(self, calendar_id, event_id, event):
        self.calls.append(("update", event_id))
        self._maybe_fail()
        if (calendar_id, event_id) not in self.events:
            raise CalendarError(404, "not found")
        self.events[(calendar_id, event_id)] = {**event, "id": event_id, "status": event.get("status", "confirmed")}
        return self.events[(calendar_id, event_id)]

    def delete(self, calendar_id, event_id):
        self.calls.append(("delete", event_id))
        self._maybe_fail()
        e = self.events.get((calendar_id, event_id))
        if e is None or e.get("status") == "cancelled":
            raise CalendarError(410, "deleted")
        e["status"] = "cancelled"

    def live(self, calendar_id):
        return {eid: e for (c, eid), e in self.events.items() if c == calendar_id and e.get("status") != "cancelled"}
