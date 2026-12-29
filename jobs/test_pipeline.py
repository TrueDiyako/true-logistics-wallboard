"""Offline test of pipeline.py: fake TraceLink, e-conomic and Dachser. Run: python test_pipeline.py"""
import pipeline as p

# ---- delivery note text as pdftotext -layout prints it (Hannover + Landskrona templates) ----
HANNOVER = """
1       4005                                     TrueSunnySlices-StrawberryDrie                                 324 KT          324 KT             417,6 KG
        MHD: 17.03.2028                      Charge: 280317                                                    324 KT          324 KT             417,6 KG
2       4004                                     TrueSunnySlices-Banana Dips                                    107 KT          107 KT             137,9 KG
"""
LANDSKRONA = """
Pos      Artikelnummer                     Var          Artikelbeteckning                             Beställnings Sändningsmä Försäljnings                 Brutto
1        106.7                                          True Mints - Peach 18-unit                                           14 KT         14 KT            4,3 KG
2        2156                                           Display V3                                                        200 DI      2.640 KT          4,3 KG
Total:                                                                                                                       14 KT         14 KT            4,3 KG
"""


def parse(txt):
    out = {}
    for _, a, _, s in p.NOTE_LINE.findall(txt):
        out[a] = out.get(a, 0) + p.qty(s)
    return out


assert parse(HANNOVER) == {"4005": 324, "4004": 107}, parse(HANNOVER)
assert parse(LANDSKRONA) == {"106.7": 14, "2156": 2640}, parse(LANDSKRONA)
DISPLAY = """
1        2147                                           DISP True 5V 100G 1/4 (MX240)                                        6 C4           6 C4            600,0 KG
         BFD: 07.01.2028                                                                                                    6 C4          6 C4             600,0 KG
         GTIN: (C4) 85713388021475
Total:                                                                                                                       6 C4           6 C4            600,0 KG
"""
assert parse(DISPLAY) == {"2147": 6}, parse(DISPLAY)                     # unit C4 (Salling 1023675, 7 Dec)

# ---- fakes ----
NOTES = {"PO-RED": {"4005": 324, "4004": 107}, "PO-DEL": {"106.7": 14}, "PO-OUT": {"6005": 4},
         "PO-CLOSED": {"1.4": 4, "2.4": 2}, "PO-GREEN": {"1.4": 4}}
DOS = {("Hannover", "PO-RED"), ("Landskrona", "PO-DEL"), ("Landskrona", "PO-OUT"), ("Landskrona", "PO-DO"),
       ("Hannover", "PO-CLOSED"), ("Hannover", "PO-GREEN")}
DELIVERED = {"PO-RED", "PO-DEL", "PO-CLOSED", "PO-GREEN"}


class FakeDachser:
    calls = 0

    def delivery_orders(self, wh, ref):
        self.calls += 1
        return [{"id": f"{wh[:3]}-{ref}", "code": "WA", "since": "", "delivery": ""}] if (wh, ref) in DOS else []

    def notes(self, wh, ref):
        self.calls += 1
        return ({f"{wh[:3]}-{ref}": {"docs": [ref.encode()], "ts": "2026-12-01T10:00:00Z"}}
                if ref in NOTES and (wh, ref) in DOS else {})

    def history(self, wh, ref):
        self.calls += 1
        if ref in DELIVERED:
            return [{"status": [{"statusDate": "2026-12-02T10:00", "event": {"code": "Z", "description": "Delivered"}}]}]
        return [{"status": [{"statusDate": "2026-12-02T10:00", "event": {"code": "A", "description": "Out for delivery"}}]}]


p.note_lines = lambda pdfs: dict(NOTES[pdfs[0].decode()])      # PDFs are stand-ins here


def line(art, picked, reserved=0):
    return {"name": art, "unit_order_count_f": str(picked), "unit_order_reserved_f": str(reserved)}


GENOBJ = {
    "1": [line("4005", 324), line("4004", 0, 107)],             # red: 4004 not picked
    "2": [line("106.7", 14)],                                    # delivered, matches
    "3": [line("6005", 4)],                                      # out for delivery, matches
    "4": [line("1", 0, 5)],                                      # delivery order only
    "5": [line("1", 0, 5)],                                      # TraceLink only
    "6": [line("1", 0, 5)],                                      # waste: left out
    "10": [line("1.4", 4), line("2.4", 2)],                      # closed, invoice cost 0
    "11": [line("1.4", 4)],                                      # closed, all good
}
OPEN = [
    {"order_id": "1", "number": "1001", "name": "PO-RED", "customer_id": "50", "state": "Hannover Warehouse", "start_date": "2026-11-30"},
    {"order_id": "2", "number": "1002", "name": "PO-DEL", "customer_id": "51", "state": "Landskrona Warehouse", "start_date": "2026-11-30"},
    {"order_id": "3", "number": "1003", "name": "PO-OUT", "customer_id": "51", "state": "Landskrona Warehouse", "start_date": "2026-12-01"},
    {"order_id": "4", "number": "1004", "name": "PO-DO", "customer_id": "1364", "state": "", "start_date": "2026-12-02"},
    {"order_id": "5", "number": "1005", "name": "Acme | PO-NONE", "customer_id": "1364", "state": "", "start_date": "2026-12-03"},
    {"order_id": "6", "number": "1006", "name": "Waste November", "customer_id": "50", "state": "", "start_date": "2026-12-03"},
    {"order_id": "7", "number": "1007", "name": "internal", "customer_id": "2", "state": "", "start_date": "2026-12-03"},
]
CLOSED = {"2010": {"order_id": "10", "number": "2010", "name": "PO-CLOSED", "customer_id": "52", "state": "Shipped"},
          "2011": {"order_id": "11", "number": "2011", "name": "PO-GREEN", "customer_id": "52", "state": "Shipped"}}
NAMES = {"50": "Dagrofa", "51": "Helsam", "52": "Arket", "1364": "True Company GmbH"}


def draft(n, lines, net=100.0, name="Arket", heading="PO"):
    return {"draftInvoiceNumber": int(n), "netAmount": net, "currency": "EUR", "date": "2026-12-01",
            "recipient": {"name": name}, "notes": {"heading": heading}, "lines": lines}


def ln(pn, q, price):
    return {"product": {"productNumber": pn}, "quantity": q, "unitNetPrice": price, "unitCostPrice": 0,
            "description": pn}


DRAFTS = {
    "2010": draft("2010", [ln("1.4", 4, 27.6), ln("2.4", 2, 0)]),              # a line at price 0
    "2011": draft("2011", [ln("1.4", 4, 55.1), {"product": {"productNumber": "96"}, "quantity": 1,
                                                "unitNetPrice": 11.04, "description": "Freight"}]),     # cost price 0 is fine
    "2012": draft("2012", [ln("1", 1, 0)], net=-50),                         # credit note
    "2013": draft("2013", [ln("1", 1, 0)], net=0),                           # 0,00 draft
    "2014": draft("2014", [ln("1", 1, 0)], name="LVK"),                      # LVK
    "2015": draft("2015", [ln("1", 1, 0)], heading="True Hannover Restock"),
    "1001": draft("1001", [ln("4005", 324, 0)]),                             # still open: already on the board
}


class FakeTL:
    def list_orders(self, filt):
        n = filt["number"].lstrip("=")
        return [CLOSED[n]] if n in CLOSED else []


class FakeEcon:
    def _get(self, url):
        return DRAFTS[url.rsplit("/", 1)[1]]


res = p.build(FakeTL(), FakeEcon(), OPEN, NAMES, lambda oid: GENOBJ[oid],
              lambda econ, path: list(DRAFTS.values()), api=FakeDachser())
by = {r["order"]: (c["stage"], r) for c in res["columns"] for r in c["orders"]}

assert set(by) == {"1001", "1002", "1003", "1004", "1005", "2010", "2011"}, sorted(by)
assert by["1001"][0] == "Delivered / ready for invoicing" and by["1001"][1]["flag"] == "red"
assert "4004: note 107, picked 0" in by["1001"][1]["why"], by["1001"][1]["why"]
assert by["1002"][0] == "Delivered / ready for invoicing" and by["1002"][1]["flag"] == ""
assert by["1003"][0] == "Out for delivery" and by["1003"][1]["flag"] == ""
assert by["1004"][0] == "Delivery order created" and by["1004"][1]["warehouse"] == "Landskrona"
assert by["1005"][0] == "Order registered" and by["1005"][1]["customer"] == "Acme"
assert by["2010"][1]["flag"] == "alert" and "price 0" in by["2010"][1]["why"]
assert by["2011"][1]["flag"] == "green", by["2011"][1]
last = res["columns"][3]["orders"]
assert [r["flag"] for r in last] == ["red", "alert", "green", ""], [r["flag"] for r in last]   # problems first
print("test_pipeline: all checks passed")

# ---- dashboard 2 comes from the same lookup: note in Dachser, still reserved in TraceLink ----
pick = res["pick"]
assert [h["order"] for h in pick["orders"]] == ["1001"], pick["orders"]        # 4004: 107 still reserved
assert pick["orders"][0]["warehouse"] == "Hannover" and pick["orders"][0]["reserved_cases"] == 107
assert pick["orders"][0]["dachser_status"].startswith("WA")

# ---- remembered facts: the next run 30 min later asks Dachser nothing ----
import datetime as dt
T0 = dt.datetime(2026, 12, 8, 8, 0, tzinfo=dt.timezone.utc)


def run(prev, minutes, force=False):
    api = FakeDachser()
    api.calls = 0
    r = p.build(FakeTL(), FakeEcon(), OPEN, NAMES, lambda oid: GENOBJ[oid],
                lambda econ, path: list(DRAFTS.values()), api=api, prev=prev, force=force,
                now_utc=T0 + dt.timedelta(minutes=minutes))
    return r, api.calls


r0, c0 = run(None, 0)
assert c0 > 0
r1, c1 = run(r0, 30)
assert c1 == 0, c1                                                # nothing due after 30 minutes
by1 = {r["order"]: r for c in r1["columns"] for r in c["orders"]}
assert by1["1001"]["flag"] == "red" and by1["1003"]["stage"] == 2             # same board from the facts
r2, c2 = run(r1, 60)
# an hour on: out-for-delivery shipment history (1003) + no-note orders near start (1004 notes, 1005 lookups)
assert 0 < c2 < c0, (c2, c0)
assert r2["facts"]["1001"]["ship"] == "delivered"
r3, c3 = run(r2, 61, force=True)
assert c3 >= c2                                                    # force: everything not delivered again

# delivered orders are never asked again, even a day later
f = r0["facts"]["1002"]; assert f["ship"] == "delivered"
assert not p.due(f, OPEN[1], T0 + dt.timedelta(days=1))
# far-future orders: once a day
far = dict(OPEN[4], start_date="2027-02-01")
assert not p.due({"note": None, "t_status": T0.isoformat()}, far, T0 + dt.timedelta(hours=5))
assert p.due({"note": None, "t_status": T0.isoformat()}, far, T0 + dt.timedelta(days=1))
# near orders without a note: hourly
assert not p.due({"note": None, "t_status": T0.isoformat()}, OPEN[3], T0 + dt.timedelta(minutes=30))
assert p.due({"note": None, "t_status": T0.isoformat()}, OPEN[3], T0 + dt.timedelta(minutes=60))
# known warehouse + delivery order: only the notes call for that warehouse
api = FakeDachser(); api.calls = 0
p.refresh(api, OPEN[3], r0["facts"]["1004"], T0 + dt.timedelta(hours=1))
assert api.calls == 1, api.calls

# ---- time budget: orders not reached keep their last fact; drafts are never dropped ----
p.BUDGET_S = -1
r4, c4 = run(r0, 120, force=True)
assert c4 == 0 and r4["carried_over"] > 0
by4 = {r["order"]: r for c in r4["columns"] for r in c["orders"]}
assert by4["1001"]["flag"] == "red" and {"2010", "2011"} <= set(by4)
r5, _ = run(None, 0)
by5 = {r["order"]: (c["stage"], r) for c in r5["columns"] for r in c["orders"]}
assert by5["1005"][0] == "Order registered" and "2010" in by5
p.BUDGET_S = 420

# ---- a PO on several Dachser orders: the delivery date decides, otherwise check by hand ----
two = [{"id": "a", "delivery": "2026-12-10"}, {"id": "b", "delivery": "2026-12-20"}]
assert p.pick_do(two, "2026-12-19")["id"] == "b"
assert p.pick_do(two, "2027-01-30") == ("ambiguous", 2)
print("test_pipeline: cache, budget and dashboard 2 checks passed")

# ---- manual Dachser references (manual_dachser_refs.json) replace the PO and drop an old lookup ----
o = {"number": "9001", "name": "Some PO that Dachser doesn't have", "customer_id": "50"}
p.REF_OVERRIDES["9001"] = "65283 # 1"
assert p.refs_of(o) == ["65283 # 1"]
DOS.add(("Hannover", "65283 # 1"))
OPEN.append(dict(o, order_id="1", state="Hannover Warehouse", start_date="2026-12-10"))
old = {"facts": {"9001": {"note": None, "t_status": T0.isoformat()}}}          # earlier lookup found nothing
r6, _ = run(old, 10)
assert r6["facts"]["9001"]["ref"] == "65283 # 1" and r6["facts"]["9001"]["wh"] == "Hannover"
r7, c7 = run(r6, 20)
assert c7 == 0, c7                                                 # looked up once, then remembered as usual
OPEN.pop(); del p.REF_OVERRIDES["9001"]
import json, os
assert json.load(open(os.path.join(os.path.dirname(os.path.abspath(p.__file__)), "manual_dachser_refs.json")))["1023479"] == "65283 # 1"
print("test_pipeline: manual reference checks passed")

# ---- closed + matching but not delivered yet: stays in "Out for delivery", not green (15 Dec) ----
DELIVERED.discard("PO-GREEN")
r8, _ = run(None, 0)
by8 = {r["order"]: (c["stage"], r) for c in r8["columns"] for r in c["orders"]}
assert by8["2011"][0] == "Out for delivery" and by8["2011"][1]["flag"] == "", by8["2011"]
assert "waiting for delivery" in by8["2011"][1]["why"], by8["2011"][1]["why"]
assert by8["2010"][1]["flag"] == "alert"                                # problems still flagged
DELIVERED.add("PO-GREEN")
r9, _ = run(None, 0)
by9 = {r["order"]: (c["stage"], r) for c in r9["columns"] for r in c["orders"]}
assert by9["2011"][0] == "Delivered / ready for invoicing" and by9["2011"][1]["flag"] == "green"
print("test_pipeline: delivered-before-green checks passed")
<<<<<<< HEAD

# ---- a Dachser order that shipped before the TraceLink order existed is an earlier order (29 Dec) ----
# Dagrofa 1023919 (created 23 Dec): rest delivery of PO 1120564733; Dachser 258-9346 shipped 9 Dec for
# the first order (invoiced as 21582). It must not make 1023919 "delivered".
rest = {"number": "1023919", "create_date": "2026-12-23 10:15:00", "name": "1120564733"}
assert p.stale({"id": "258-9346", "delivery": "2026-12-09"}, rest)
assert not p.stale({"id": "258-9999", "delivery": "2026-12-29"}, rest)
assert not p.stale({"id": "x", "delivery": "2026-12-22"}, rest)            # within STALE_DAYS
assert not p.stale({"id": "x", "delivery": ""}, rest) and not p.stale({"id": "x", "delivery": "2026-12-01"}, {})


class OldOnly(FakeDachser):
    def delivery_orders(self, wh, ref):
        self.calls += 1
        return [{"id": "258-9346", "code": "WV", "since": "", "delivery": "2026-12-09"}] if wh == "Landskrona" else []

    def notes(self, wh, ref):
        self.calls += 1
        return {"258-9346": {"docs": [b"PO-DEL"], "ts": "2026-12-07T14:00:00Z"}} if wh == "Landskrona" else {}


o = dict(rest, order_id="99", state="Landskrona Warehouse", start_date="2026-12-29", customer_id="50")
f = p.refresh(OldOnly(), o, None, T0)
assert not f.get("do") and f.get("note") is None and f.get("ignored") == ["258-9346"], f
assert p.open_row(o, NAMES, [line("2.15", 0, 38)], f)["stage"] == 0
# the same order with a new Dachser order next to the old one: the new one is used
class OldAndNew(OldOnly):
    def delivery_orders(self, wh, ref):
        return super().delivery_orders(wh, ref) + ([{"id": "258-9800", "code": "WN", "since": "", "delivery": "2026-12-30"}]
                                                   if wh == "Landskrona" else [])
f2 = p.refresh(OldAndNew(), o, None, T0)
assert f2["do"] == "258-9800" and f2.get("note") is None, f2           # the old note is not used for the new order
assert p.REF_OVERRIDES["1023919"] == "1120564733 - rest"
print("test_pipeline: earlier-shipment checks passed")
=======
>>>>>>> 4db1134db1a936febee8379a06f175c72c2f0989
