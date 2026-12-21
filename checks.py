"""Protocol checks independent of the model experiment."""

from rooms import BASE, human, prepare, rpc, save
from bridge import Bridge
import secrets
import base64
from concurrent.futures import ThreadPoolExecutor
import time

room = prepare()
a, b = [Bridge(BASE / room / s / "seat.json").config for s in "AB"]
results = {}


def test(name, condition):
    if not condition:
        raise AssertionError(name)
    print("PASS", name, flush=True)
    results[name] = True


test("bad key", rpc(dict(a, key="bad"), "create").get("error") == "UNAUTHORIZED")
test("guest cannot create", rpc(b, "create").get("error") == "OWNER_ONLY")
test("create", rpc(a, "create").get("created") == room)
test(
    "duplicate room",
    rpc(dict(a, session=secrets.token_hex(20)), "create").get("error") == "ROOM_EXISTS",
)
test(
    "bad invitation", rpc(dict(b, invite="wrong"), "join").get("error") == "BAD_INVITE"
)
test("before join", rpc(b, "history").get("error") == "NOT_MEMBER")
test("join", rpc(b, "join").get("joined") == room)
test(
    "seat occupied",
    rpc(dict(b, session=secrets.token_hex(20)), "join").get("error") == "SEAT_BUSY",
)
msg = dict(
    text="test", mid="1", filename="only.txt", data=base64.b64encode(b"one").decode()
)
test("first send", rpc(a, "send", **msg)["sent"] == 1)
test("retry", rpc(a, "send", **msg)["sent"] == 1)
test("conflict", rpc(a, "send", **dict(msg, text="two")).get("error") == "ID_CONFLICT")
test("late receive", rpc(b, "wait", after=0, seconds=0)["message"]["seq"] == 1)
test("no echo", rpc(a, "wait", after=0, seconds=0) == {"timeout": True})
second = prepare()
other = Bridge(BASE / second / "A/seat.json").config
rpc(other, "create")
test(
    "cross room file",
    rpc(dict(a, room=second), "file", seq=1).get("error") == "NOT_MEMBER",
)
rpc(other, "stop")
with ThreadPoolExecutor(1) as pool:
    w = pool.submit(rpc, b, "wait", after=1, seconds=12)
    time.sleep(3)
    test("waiting", not w.done())
    test("human stop", rpc(human(room, "B"), "stop")["stopped"])
    test("release", w.result(timeout=5).get("stopped"))
test("reject writes", rpc(a, "send", text="hi", mid="2").get("error") == "STOPPED")
test("history retained", len(rpc(human(room), "history")["items"]) == 1)
save(BASE / "checks.json", dict(room=room, checks=results))
