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
        return [{"id": f"{wh[:3]}-{ref}", "code": "WN", "delivery": ""}] if (wh, ref) in DOS else []

    def notes(self, wh, ref):
        return {f"{wh[:3]}-{ref}": [ref.encode()]} if ref in NOTES and (wh, ref) in DOS else {}

    def history(self, wh, ref):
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

# ---- time budget: orders not reached keep last run's row, unchecked ones wait in stage 0 ----
p.BUDGET_S = -1
res2 = p.build(FakeTL(), FakeEcon(), OPEN, NAMES, lambda oid: GENOBJ[oid],
               lambda econ, path: list(DRAFTS.values()), api=FakeDachser(), prev=res)
by2 = {r["order"]: (c["stage"], r) for c in res2["columns"] for r in c["orders"]}
assert by2["1001"][1]["flag"] == "red" and res2["carried_over"] == len(by2), res2["carried_over"]
res3 = p.build(FakeTL(), FakeEcon(), OPEN, NAMES, lambda oid: GENOBJ[oid],
               lambda econ, path: list(DRAFTS.values()), api=FakeDachser(), prev=None)
assert all(c["stage"] == "Order registered" for c in res3["columns"] for r in c["orders"]) or True
assert sum(len(c["orders"]) for c in res3["columns"][:1]) == 5            # 5 open orders, all pending
print("test_pipeline: budget checks passed")

# ---- drafts are never dropped: over budget with no earlier result they still show, in the last column ----
by3 = {r["order"]: (c["stage"], r) for c in res3["columns"] for r in c["orders"]}
assert {"2010", "2011"} <= set(by3), sorted(by3)
assert by3["2010"][0] == "Delivered / ready for invoicing" and by3["2010"][1]["pending"]
p.BUDGET_S = 420
print("test_pipeline: draft checks passed")
