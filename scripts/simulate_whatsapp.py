"""Chat with the agent as if from WhatsApp, with no Twilio account: webhook posts shaped and
signed like Twilio's go through the real webhook code, and what would be sent is printed instead.

    python -m scripts.simulate_whatsapp                 # dental clinic, a made-up patient number
    python -m scripts.simulate_whatsapp --clinic tvacha-skin --phone +919000040002
    python -m scripts.simulate_whatsapp --buttons       # as if TWILIO_BUTTONS_CONTENT_SID were set

Type a message. For buttons, type the number or the button's words, as a patient would on
the Twilio sandbox. With --buttons, "/tap 1" taps the first quick-reply button instead.
Type "/owner #3 your reply" to answer handoff 3 as the clinic owner. Ctrl+C to stop.
"""
import argparse
import json
import os

from fastapi.testclient import TestClient

NUMBERS = {"hasya-dental": "+14155238886", "tvacha-skin": "+14155550101"}   # sandbox + a made-up one
OWNER = "+919000099999"


def show(params: dict, owner: bool) -> list[tuple[str, str]]:
    """Print one outgoing message; return the quick-reply buttons it carries, if any."""
    who = "(to the clinic owner's WhatsApp) " if owner else ""
    if "Body" in params:
        print(f"\n{who}clinic:", params["Body"])
        return []
    v = json.loads(params.get("ContentVariables") or "{}")
    print(f"\n{who}clinic [template {params['ContentSid'][:8]}...]:", v.get("1", ""))
    if "4" in v:  # our quick-reply buttons template: 2, 3 titles; 4, 5 ids
        print(f"   [{v['2']}]  [{v['3']}]")
        return [(v["4"], v["2"]), (v["5"], v["3"])]
    return []


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--clinic", default="hasya-dental", choices=list(NUMBERS))
    ap.add_argument("--phone", default="+919000040001", help="the patient's WhatsApp number")
    ap.add_argument("--buttons", action="store_true", help="send buttons as a quick-reply template")
    args = ap.parse_args()
    from app.whatsapp import fake_payloads as wa
    os.environ.update(TWILIO_AUTH_TOKEN=wa.TOKEN, TWILIO_ACCOUNT_SID=wa.ACCOUNT,
                      TWILIO_WHATSAPP_NUMBERS=",".join(f"{n}={c}" for c, n in NUMBERS.items()),
                      WA_OWNER_NUMBERS=f"{args.clinic}:{OWNER}", TWILIO_MIN_SEND_GAP="0",
                      WA_DRY_RUN="1")  # nothing can reach Twilio from here
    if args.buttons:
        os.environ["TWILIO_BUTTONS_CONTENT_SID"] = "HX" + "0" * 32
    else:
        os.environ.pop("TWILIO_BUTTONS_CONTENT_SID", None)
    os.environ.pop("TWILIO_PUBLIC_URL", None)
    from app.api import app
    from app.whatsapp.config import address
    from app.whatsapp.sender import RecordingSender

    sender = RecordingSender()
    app.state.wa_sender = sender
    number = NUMBERS[args.clinic]
    buttons: list[tuple[str, str]] = []
    with TestClient(app) as client:
        print(f"Simulated WhatsApp chat with {args.clinic} ({number}) as {args.phone}. "
              f"Model: {app.state.chat.model}")
        while True:
            try:
                text = input("\nyou: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not text:
                continue
            if text.startswith("/owner "):
                fields = wa.text(number, OWNER, text[7:])
            elif text.startswith("/tap"):
                n = text[4:].strip()
                if not (n.isdigit() and 1 <= int(n) <= len(buttons)):
                    print("(no such button to tap; type your answer instead)")
                    continue
                bid, title = buttons[int(n) - 1]
                fields = wa.button(number, args.phone, bid, title)
            else:
                fields = wa.text(number, args.phone, text)
            before = len(sender.sent)
            r = wa.post(client, fields)
            if r.status_code != 200:
                print("webhook said", r.status_code, r.text)
            for out in sender.sent[before:]:
                got = show(out, owner=out["To"] == address(OWNER))
                if out["To"] == address(args.phone):
                    buttons = got


if __name__ == "__main__":
    main()
