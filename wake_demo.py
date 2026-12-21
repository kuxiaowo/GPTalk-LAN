"""One real persistent Codex thread, plus a scripted LAN sender."""

import secrets
import sys
import time
from bridge import Bridge
from demo import run
from rooms import BASE, prepare, save


def main(exe):
    room = prepare()
    sender = Bridge(BASE / room / "A" / "seat.json")
    print("Room", room, flush=True)
    if "created" not in sender.call("create", {}):
        raise RuntimeError("Room creation failed")
    secret = secrets.token_hex(4)
    challenge = secrets.token_hex(5)
    prompt = (
        f"Remember {secret}. Call gptalk join, then gptalk listen. Reply READY and finish this turn immediately. "
        "On the next GPTalk notification, call history and reply to message 1 using gptalk send "
        "with mid=b1, reply=1, text consisting only of the remembered code, a space and the incoming code. "
        "Then finish. Never call wait."
    )

    def trigger():
        print("First turn finished. Delaying LAN message.", flush=True)
        time.sleep(10)
        result = sender.call("send", dict(mid="a1", text=challenge))
        if result.get("sent") != 1:
            raise RuntimeError("LAN message failed")

    try:
        events = run(exe, room, "B", prompt, on_idle=trigger)
        turns = [e["turn"] for e in events if e.get("status") == "completed"]
        items = sender.call("history", {})["items"]
        if (
            len(set(turns)) != 2
            or len(items) != 2
            or items[1]["sender"] != "B"
            or items[1]["reply"] != 1
            or items[1]["text"] != secret + " " + challenge
            or any(e.get("tool") == "wait" for e in events)
        ):
            raise RuntimeError("No verified wake reply")
        save(BASE / room / "wake.json", dict(events=events, verified=True))
        print("PASS: same thread, two turns, exact codes, LAN reply")
    finally:
        sender.call("stop", {})


if __name__ == "__main__":
    main(sys.argv[1])
