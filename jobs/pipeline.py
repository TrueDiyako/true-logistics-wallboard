"""
pipeline.py - dashboard 3 "Order pipeline": every open TraceLink sales order sorted into four
stages, checked against Dachser (Hannover + Landskrona) and e-conomic (agreed with Marc, 3 Dec 2026).

Stages
  0 Order registered          in TraceLink, no delivery order in Dachser
  1 Delivery order created    delivery order in Dachser, no delivery note yet
  2 Out for delivery          delivery note in Dachser, not delivered yet
                              red = TraceLink pick differs from the delivery note
  3 Delivered / ready for     Dachser shipment history says delivered (order still open), or the
    invoicing                 order is closed and has a draft invoice in e-conomic
                              red   = delivery note and TraceLink pick differ
                              alert = closed, but the invoice differs from pick / note, or an
                                      invoice line has price 0
                              green = delivered (Dachser shipment history) and all match: the
                                      invoice just needs sending. A closed order that isn't
                                      delivered yet stays in "Out for delivery".
                              none  = matches, but the order is still open in TraceLink

Left out: waste orders; on the invoicing side credit notes, 0,00 drafts, LVK, True Hannover
Restock and drafts for orders that are still open (those are on the board already).

Dachser calls per order: deliveryorderstatus (does a delivery order exist), deliverynotes
(note + its lines, read from the PDF with pdftotext) and shipmenthistory (delivered?).
Keys: DACHSER_STATUS_KEY / DACHSER_NOTES_KEY (Hannover warehouse), DACHSER_LANDSKRONA_KEY
(Landskrona: everything), DACHSER_TT_47379200 (Hannover shipment history).
"""
import base64
import datetime as dt
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

import dachser_notes

DACHSER_BASE = "https://api-gateway.dachser.com"
GMBH_CUSTOMER = "1364"
SKIP_CUSTOMERS = {"0", "2", "1128", "1129", "3019"}          # internal; GmbH (1364) is shown
WASTE_WORDS = ("waste", "spild", "destruction", "destruktion")
INVOICE_SKIP_WORDS = ("lvk", "hannover restock")             # customer name or heading
SERVICE_WORDS = ("freight", "fragt", "transport", "shipping", "porto")   # invoice lines not picked
SERVICE_PRODUCTS = {"96"}
REF_MIN, REF_MAX = 4, 35        # Dachser reference-number1 limits
PACE_S = 0.6                    # Dachser: 1 call/second per key; two keys alternate
RETRIES = 4
MATCH_DAYS = 3                  # a PO on several Dachser orders: the one delivering closest to the deadline
<<<<<<< HEAD
STALE_DAYS = 2                  # a Dachser delivery order that shipped this many days before the TraceLink order
                                # was created belongs to an earlier order with the same PO (Dagrofa 1023919,
                                # 29 Dec: rest delivery of PO 1120564733 matched the 9 Dec shipment, already
                                # invoiced as 21582) - ignored
=======
>>>>>>> 4db1134db1a936febee8379a06f175c72c2f0989
HORIZON_DAYS = 14               # orders starting later: Dachser is asked once a day
RECHECK_MIN = 55                # nearer orders / shipments: at most once an hour (runs are every 30 min)
DS_STATUS = {"WN": "sent to warehouse", "WK": "in preparation", "WB": "picking started",
             "WA": "ready for dispatch", "WV": "loading", "WF": "order faulty", "0": "no status"}
# Time budget per run (the whole live job has 25 minutes). Orders not reached keep last run's result;
# the order rotates so every order is re-checked within a few runs.
BUDGET_S = int(os.environ.get("PIPELINE_BUDGET_S", "420") or 420)
STAGES = ["Order registered", "Delivery order created", "Out for delivery",
          "Delivered / ready for invoicing"]
UNIT = r"(?:[A-Z][A-Z0-9]{0,3})"     # any Dachser unit code: KT, DI, C4 (quarter-pallet display), PAL ...
NOTE_LINE = re.compile(r"^\s*(\d{1,3})\s+(\S+)\s+.*?\s(\d[\d.]*)\s+" + UNIT + r"\s+(\d[\d.]*)\s+" + UNIT + r"\b", re.M)


def _env(*names):
    for n in names:
        v = os.environ.get(n, "").strip()
        if v and v.upper() != "PENDING":
            return v
    return ""


def keys():
    """Which key each warehouse uses for each Dachser API."""
    lsk = _env("DACHSER_LANDSKRONA_KEY")
    return {
        "Hannover": {"status": _env("DACHSER_STATUS_KEY"), "notes": _env("DACHSER_NOTES_KEY"),
                     "history": _env("DACHSER_TT_47379200", "DACHSER_API_KEY")},
        "Landskrona": {"status": lsk, "notes": lsk, "history": lsk or _env("DACHSER_TT_47706003")},
    }


NO_KEYS = {"Hannover": {"status": "", "notes": "", "history": ""},
           "Landskrona": {"status": "", "notes": "", "history": ""}}


class NoAnswer(Exception):
    pass


class DachserApi:
    """The three Dachser calls the pipeline needs. Swappable in tests."""

    def __init__(self, key_map=None):
        self.k = key_map or keys()
        self.calls = 0
        self._last = {}

    def _get(self, key, path, params):
        if not key:
            return 0, {}
        req = urllib.request.Request(f"{DACHSER_BASE}{path}?{urllib.parse.urlencode(params)}",
                                     headers={"X-API-Key": key, "Accept": "application/json"})
        last = None
        for attempt in range(RETRIES + 1):
            wait = PACE_S - (time.time() - self._last.get(key, 0))
            if wait > 0:
                time.sleep(wait)
            self._last[key] = time.time()
            self.calls += 1
            try:
                with urllib.request.urlopen(req, timeout=40) as r:
                    return r.status, json.loads(r.read() or b"{}")
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:          # rate limit / Dachser-side: wait and ask again
                    last = e
                    time.sleep(1.5 * (attempt + 1))
                    continue
                return e.code, {}                           # 401 not subscribed, 400 odd text, 422 nothing
            except (TimeoutError, OSError, ValueError) as e:
                last = e
                time.sleep(2 * (attempt + 1))
        raise NoAnswer(f"{type(last).__name__}: {last}")

    def delivery_orders(self, wh, ref):
        """Dachser delivery orders for this reference: [{id, code, since, delivery}]"""
        code, body = self._get(self.k[wh]["status"], "/rest/v2/deliveryorderstatus", {"reference-number1": ref})
        out = []
        for x in body.get("deliveryOrders") or []:
            st = sorted(x.get("status") or [], key=lambda s: s.get("statusSequence") or 99)
            ev = (st[0].get("event") or {}) if st else {}
            out.append({"id": x.get("id"), "code": ev.get("code", ""),
                        "since": str(st[0].get("statusDate", ""))[:16] if st else "",
                        "delivery": str(x.get("deliveryDate", ""))[:10]})
        return out

    def notes(self, wh, ref):
        """Delivery notes: {delivery order id: {"docs": [pdf bytes], "ts": latest document time}}"""
        code, body = self._get(self.k[wh]["notes"], "/rest/v2/deliverynotes", {"reference-number1": ref})
        out = {}
        for x in body.get("deliveryOrders") or []:
            docs = [d for d in x.get("documents") or [] if d.get("fileContentBase64")]
            if docs:
                out[x.get("id")] = {"docs": [base64.b64decode(d["fileContentBase64"]) for d in docs],
                                    "ts": max(str(d.get("timestamp", "")) for d in docs)}
        return out

    def history(self, wh, ref):
        code, body = self._get(self.k[wh]["history"], "/rest/v2/shipmenthistory", {"tracking-number": ref})
        return body.get("shipments") or []


# ----------------------------- helpers -------------------------------------
def fnum(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def qty(s):
    return float(str(s).replace(".", "").replace(",", "."))


def note_lines(pdfs):
    """Article -> shipped quantity, from the delivery note PDF(s). Needs pdftotext (poppler)."""
    out = {}
    for pdf in pdfs:
        with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
            f.write(pdf)
            f.flush()
            txt = subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, text=True,
                                 timeout=60).stdout
        for _, art, _ordered, shipped in NOTE_LINE.findall(txt):
            out[art] = out.get(art, 0) + qty(shipped)
    return out


def picked_lines(genobj):
    """Article -> (picked, still reserved) from the TraceLink order lines."""
    out = {}
    for g in genobj:
        a = str(g.get("name") or "").strip()
        p, r = out.get(a, (0.0, 0.0))
        out[a] = (p + fnum(g.get("unit_order_count_f")), r + fnum(g.get("unit_order_reserved_f")))
    return out


def compare(a, b, a_name, b_name):
    """Differences between two article->qty maps, as short text ('4004: note 107, picked 0')."""
    diffs = []
    for art in sorted(set(a) | set(b)):
        x, y = round(a.get(art, 0)), round(b.get(art, 0))
        if x != y:
            diffs.append(f"{art}: {a_name} {x}, {b_name} {y}")
    return diffs


# Manual Dachser references (jobs/manual_dachser_refs.json): TraceLink order number -> reference-number1 of
# the Dachser delivery order, for orders whose PO doesn't match what is in Dachser (Marc, 9 Dec 2026)
try:
    REF_OVERRIDES = {k: v for k, v in json.load(open(os.path.join(os.path.dirname(__file__), "manual_dachser_refs.json"),
                                                    encoding="utf-8")).items() if not k.startswith("_")}
except (OSError, ValueError):
    REF_OVERRIDES = {}


def refs_of(order):
    manual = REF_OVERRIDES.get(str(order.get("number", "")))
    if manual:
        return [manual]
    return [r for r in dachser_notes.refs_of(order) if REF_MIN <= len(r) <= REF_MAX]


def customer_of(order, names):
    cust, name = str(order.get("customer_id", "")), str(order.get("name") or "")
    if cust == GMBH_CUSTOMER and "|" in name:
        return name.split("|", 1)[0].strip()
    return names.get(cust, "")


def warehouses_for(state):
    s = (state or "").strip().lower()
    if s == "landskrona warehouse":
        return ["Landskrona"]
    if s == "hannover warehouse":
        return ["Hannover"]
    return ["Hannover", "Landskrona"]


def is_waste(order, customer):
    text = f"{order.get('name') or ''} {customer}".lower()
    return any(w in text for w in WASTE_WORDS)


def shipment_state(ships, start=None):
    """delivered / in transit / booked / cancelled / None, plus a short text for the card."""
    if not ships:
        return None, ""
    live = [s for s in ships if not _cancelled(s)]
    if not live:
        return "cancelled", "Cancelled in Dachser"
    best = None
    for s in live:
        codes = {str((e.get("event") or {}).get("code") or "") for e in s.get("status") or []}
        st = "delivered" if "Z" in codes else "in transit" if codes - {"", "0", "K"} else "booked"
        rank = ["delivered", "in transit", "booked"].index(st)
        if best is None or rank < best[0]:
            best = (rank, st, s)
    _, st, s = best
    ev = sorted(s.get("status") or [], key=lambda e: str(e.get("statusDate") or ""))
    last = ev[-1] if ev else {}
    when = str(last.get("statusDate") or "")[:10]
    desc = str((last.get("event") or {}).get("description") or st)
    return st, f"{desc} {when}".strip()


def _cancelled(ship):
    return any((e.get("event") or {}).get("code") == "K"
               and "cancel" in str((e.get("event") or {}).get("description", "")).lower()
               for e in ship.get("status") or [])


# ----------------------------- one Dachser lookup per order, remembered ----------
# The result for each order ("fact") is kept between runs, and Dachser is only asked what can have
# changed (Marc, 8 Dec 2026, to stay within Dachser's 1,000 calls per key per day):
#   - delivered: never asked again
#   - delivery note read: the note doesn't change - only the shipment history, at most hourly
#   - no note yet: hourly when the order starts within HORIZON_DAYS, otherwise once a day;
#     once the warehouse / delivery order is known, only that warehouse is asked
# The same facts feed dashboard 2 ("Picked by Dachser, not in TraceLink").
def _age_min(ts, now):
    try:
        return (now - dt.datetime.fromisoformat(ts)).total_seconds() / 60
    except (TypeError, ValueError):
        return 1e9


def due(fact, order, now, force=False):
    """Does this order need Dachser calls this run? (False = the remembered fact is current enough)"""
    if force or not fact:
        return True
    if fact.get("ship") == "delivered":
        return False
    if fact.get("note") is not None:
        return _age_min(fact.get("t_hist"), now) >= RECHECK_MIN
    horizon = (now.date() + dt.timedelta(days=HORIZON_DAYS)).isoformat()
    if str(order.get("start_date") or "")[:10] > horizon:
        return str(fact.get("t_status") or "")[:10] != now.date().isoformat()
    return _age_min(fact.get("t_status"), now) >= RECHECK_MIN


<<<<<<< HEAD
def stale(do, order):
    """True when this Dachser delivery order shipped well before the TraceLink order existed."""
    try:
        shipped = dt.date.fromisoformat(str(do.get("delivery") or "")[:10])
        created = dt.date.fromisoformat(str(order.get("create_date") or "")[:10])
    except ValueError:
        return False
    return (created - shipped).days > STALE_DAYS


=======
>>>>>>> 4db1134db1a936febee8379a06f175c72c2f0989
def pick_do(dos, deadline):
    """The Dachser delivery order for this TraceLink order, or ('ambiguous', n)."""
    if len(dos) == 1:
        return dos[0]
    cands = []
    for d in dos:
        try:
            cands.append((abs((dt.date.fromisoformat(d["delivery"]) - dt.date.fromisoformat(deadline)).days), d["id"], d))
        except (TypeError, ValueError):
            pass
    cands = [c for c in cands if c[0] <= MATCH_DAYS]
    return min(cands)[2] if cands else ("ambiguous", len(dos))


def refresh(api, order, fact, now):
    """Ask Dachser what is due for one order; returns the updated fact."""
    f = dict(fact or {})
    f.setdefault("note", None)
    stamp = now.isoformat()
    if f.get("note") is not None:                                   # note read: only the shipment moves
        f["ship"], f["ship_text"] = shipment_state(api.history(f["wh"], f["ref"]))
        f["t_hist"] = stamp
        return f
    if f.get("do") and f.get("wh") and f.get("ref"):               # delivery order known: is the note there?
        notes = api.notes(f["wh"], f["ref"])
        f["t_status"] = stamp
    else:                                                           # find the delivery order
        notes = None
        refs = refs_of(order)
        for wh in ([f["wh"]] if f.get("wh") else warehouses_for(order.get("state"))):
            for ref in refs:
<<<<<<< HEAD
                found = api.delivery_orders(wh, ref)
                dos = [d for d in found if not stale(d, order)]
                old = sorted(d["id"] for d in found if stale(d, order))
                if old:
                    f["ignored"] = old
=======
                dos = api.delivery_orders(wh, ref)
>>>>>>> 4db1134db1a936febee8379a06f175c72c2f0989
                if not dos:
                    continue
                d = pick_do(dos, str(order.get("deadline_date") or "")[:10])
                f.update(wh=wh, ref=ref)
                if isinstance(d, tuple):
                    f.update(do="", ambiguous=d[1])
                else:
                    f.update(do=d["id"], code=d["code"], since=d["since"], delivery=d["delivery"], ambiguous=0)
                notes = api.notes(wh, ref)
                break
            if f.get("ref"):
                break
        f["t_status"] = stamp
    if notes and not f.get("ambiguous"):
<<<<<<< HEAD
        notes = {k: v for k, v in notes.items() if k not in set(f.get("ignored") or [])}
    if notes and not f.get("ambiguous"):
=======
>>>>>>> 4db1134db1a936febee8379a06f175c72c2f0989
        key = f["do"] if f.get("do") in notes else next(iter(notes))
        f["do"] = key
        f["note"] = note_lines(notes[key]["docs"])
        f["note_ts"] = notes[key]["ts"]
        f["ship"], f["ship_text"] = shipment_state(api.history(f["wh"], f["ref"]))
        f["t_hist"] = stamp
    return f


def open_row(order, names, genobj, fact):
    customer = customer_of(order, names)
    row = {"order": order["number"], "customer": customer, "po": str(order.get("name") or "").strip(),
           "due": str(order.get("deadline_date") or order.get("start_date") or "")[:10],
           "warehouse": (fact or {}).get("wh", ""), "stage": 0, "flag": "", "why": ""}
    f = fact or {}
    if f.get("ambiguous"):
        row.update(stage=1, flag="red", why=f"PO on {f['ambiguous']} Dachser orders - check by hand")
        return row
    if not f.get("do"):
        return row
    row["stage"] = 1
    if f.get("note") is None:
        return row
    picked = picked_lines(genobj)
    diffs = compare(f["note"], {a: p for a, (p, _) in picked.items() if p or a in f["note"]}, "note", "picked")
    row["stage"] = 3 if f.get("ship") == "delivered" else 2
    if f.get("ship") == "cancelled":
        row["why"] = f.get("ship_text", "")
    if diffs:
        row["flag"] = "red"
        row["why"] = "; ".join(diffs[:3]) + (f" (+{len(diffs) - 3} more)" if len(diffs) > 3 else "")
    elif row["stage"] == 3:
        row["why"] = "Matches the delivery note - close in TraceLink to invoice"
    return row


# ----------------------------- closed orders with a draft invoice ----------
def invoice_lines(draft):
    out, zero = {}, False
    for ln in draft.get("lines") or []:
        pn = str((ln.get("product") or {}).get("productNumber") or "").strip()
        desc = str(ln.get("description") or "").lower()
        if pn and fnum(ln.get("quantity")) and fnum(ln.get("unitNetPrice")) == 0:
            zero = True                                 # a line invoiced at price 0 (Marc, 3 Dec)
        if not pn or pn in SERVICE_PRODUCTS or any(w in desc for w in SERVICE_WORDS):
            continue
        out[pn] = out.get(pn, 0) + fnum(ln.get("quantity"))
    return out, zero


def invoice_row(draft, tl_order, genobj, fact, names):
    n = str(draft.get("draftInvoiceNumber"))
    heading = str((draft.get("notes") or {}).get("heading") or "").strip()
    customer = str((draft.get("recipient") or {}).get("name") or "")
    row = {"order": n, "customer": customer, "po": heading, "due": str(draft.get("date") or "")[:10],
           "warehouse": "", "stage": 3, "flag": "", "why": "",
           "invoice": f'{fnum(draft.get("netAmount")):,.2f} {draft.get("currency", "")}'}
    inv, zero = invoice_lines(draft)
    problems = []
    f = fact or {}
    if not tl_order:
        problems.append("no TraceLink order")
    else:
        row["customer"] = customer_of(tl_order, names) or customer
        row["po"] = str(tl_order.get("name") or "").strip() or heading
        picked = {a: p for a, (p, _) in picked_lines(genobj).items() if p}
        problems += [f"invoice vs pick - {x}" for x in compare(inv, picked, "invoice", "picked")]
        row["warehouse"] = f.get("wh", "")
        if f.get("note") is not None:
            problems += [f"invoice vs note - {x}" for x in compare(inv, f["note"], "invoice", "note")]
        elif not f.get("do"):
            row["why"] = "No Dachser delivery note found"
    if zero:
        problems.append("price 0 on the invoice")
    # Only invoice what Dachser has delivered (Marc, 15 Dec 2026): until the shipment history says
    # delivered, a closed order stays in "Out for delivery" and is never green
    delivered = f.get("ship") == "delivered"
    if not delivered:
        row["stage"] = 2
    if problems:
        row["flag"] = "alert"
        row["why"] = "; ".join(problems[:3]) + (f" (+{len(problems) - 3} more)" if len(problems) > 3 else "")
    elif delivered:
        row["flag"] = "green"
        row["why"] = row["why"] or "Delivered; invoice = pick = delivery note: ready to send"
    else:
        row["why"] = row["why"] or (f"Invoice ready - waiting for delivery ({f['ship_text']})" if f.get("ship_text")
                                    else "Invoice ready - waiting for Dachser to confirm delivery")
    return row


def draft_invoices(econ, collection):
    """Draft invoices worth checking (full detail with lines)."""
    out = []
    for d in collection(econ, "/invoices/drafts"):
        name = str((d.get("recipient") or {}).get("name") or d.get("customer", {}).get("name") or "").lower()
        heading = str((d.get("notes") or {}).get("heading") or "").lower()
        if fnum(d.get("netAmount")) <= 0:                     # credit notes and 0,00 drafts
            continue
        if any(w in name or w in heading for w in INVOICE_SKIP_WORDS):
            continue
        out.append(d)
    return out


def draft_stub(d):
    """A draft invoice not checked yet (time budget or Dachser silent): still shown, so nothing
    waiting to be invoiced disappears from the board."""
    return {"order": str(d.get("draftInvoiceNumber")), "customer": str((d.get("recipient") or {}).get("name") or ""),
            "po": str((d.get("notes") or {}).get("heading") or "").strip(), "due": str(d.get("date") or "")[:10],
            "warehouse": "", "stage": 3, "flag": "", "why": "Draft invoice - not checked yet", "pending": True,
            "invoice": f'{fnum(d.get("netAmount")):,.2f} {d.get("currency", "")}'}


# ----------------------------- build ---------------------------------------
def pick_view(items, facts, now, calls, no_answer):
    """Dashboard 2 ("Picked by Dachser, not in TraceLink") from the same Dachser facts: a delivery
    note exists while TraceLink still has reservations. Same payload as dachser_notes.build."""
    hits = []
    for o, names_customer, genobj in items:
        f = facts.get(str(o["number"])) or {}
        reserved = sum(fnum(g.get("unit_order_reserved_f")) for g in genobj)
        if reserved <= 0 or not (f.get("note") is not None or f.get("ambiguous")):
            continue
        note_days = None
        try:
            nd = dt.datetime.fromisoformat(str(f.get("note_ts", "")).replace("Z", "+00:00"))
            note_days = (now.date() - nd.date()).days
        except ValueError:
            pass
        code = f.get("code", "")
        hits.append({"order": o["number"], "customer": names_customer, "po": f.get("ref", ""),
                     "reserved_cases": round(reserved), "note": f.get("note_ts", ""),
                     "dachser_status": f"{code} {DS_STATUS.get(code, '')}".strip(),
                     "check_by_hand": bool(f.get("ambiguous")), "warehouse": f.get("wh", ""), "note_days": note_days})
    hits.sort(key=lambda h: h["note"] or "9")
    k = keys()
    return {"connected": bool(k["Hannover"]["notes"] or k["Landskrona"]["notes"]), "count": len(hits),
            "orders": hits, "checked": len(items), "dachser_calls": calls,
            "status_key": bool(k["Hannover"]["status"]), "checked_at": now.isoformat(), "no_answer": no_answer}


def build(tl, econ, orders, names, genobj_of, collection, api=None, now_utc=None, prev=None, force=False):
    """orders: open TraceLink sales orders (locked=0). prev: last run's payload (its Dachser facts are
    reused; see due()). Returns the dashboard payload, with "pick" = the dashboard 2 payload."""
    api = api or DachserApi()
    t0 = time.time()
    now = now_utc or dt.datetime.now(dt.timezone.utc)
    facts = dict((prev or {}).get("facts") or {})
    rows, errors, skipped = [], [], 0
    open_numbers = set()
    todo, pick_items = [], []
    for o in orders:
        cust = str(o.get("customer_id", ""))
        if o.get("delete_dt") or cust in SKIP_CUSTOMERS:
            continue
        open_numbers.add(str(o["number"]))
        if not is_waste(o, customer_of(o, names)):
            todo.append(("open", o))
    for d in draft_invoices(econ, collection):
        if str(d.get("draftInvoiceNumber")) not in open_numbers:
            todo.append(("draft", d))
    # drafts first (what is ready to invoice), then nearest start date
    todo.sort(key=lambda t: (t[0] != "draft", str(t[1].get("start_date") or "") if t[0] == "open" else ""))
    for kind, x in todo:
        n = str(x["number"] if kind == "open" else x.get("draftInvoiceNumber"))
        if n in REF_OVERRIDES and n in facts and facts[n].get("manual") != REF_OVERRIDES[n]:
            facts.pop(n)                                   # manual reference added/changed: look it up afresh
        try:
            if kind == "open":
                o, genobj = x, genobj_of(x["order_id"])
            else:
                detail = econ._get(f"https://restapi.e-conomic.com/invoices/drafts/{n}")
                found = tl.list_orders({"number": f"={n}", "order_group_id": "=129"})
                o = found[0] if found else None
                if o and str(o.get("customer_id")) in SKIP_CUSTOMERS:
                    continue
                genobj = genobj_of(o["order_id"]) if o else []
            if o and refs_of(o) and due(facts.get(n), o, now, force):
                if time.time() - t0 > BUDGET_S:
                    skipped += 1                                   # checked next run; last fact shown
                else:
                    facts[n] = refresh(api, o, facts.get(n), now)
                    if n in REF_OVERRIDES:
                        facts[n]["manual"] = REF_OVERRIDES[n]
            if kind == "open":
                rows.append(open_row(o, names, genobj, facts.get(n)))
                pick_items.append((o, customer_of(o, names), genobj))
            else:
                rows.append(invoice_row(detail, o, genobj, facts.get(n), names))
        except NoAnswer as e:
            errors.append(f"{n}: {e}")
            if kind == "open":
                rows.append(open_row(x, names, genobj_of(x["order_id"]), facts.get(n)))
            else:
                rows.append(draft_stub(x))
    if rows and len(errors) > max(3, 0.25 * len(rows)):
        raise RuntimeError(f"Dachser did not answer for {len(errors)} orders (e.g. {errors[0]})")
    keep = {str(r["order"]) for r in rows}
    facts = {k: v for k, v in facts.items() if k in keep}           # closed / invoiced orders drop out
    order_flag = {"red": 0, "alert": 1, "green": 2, "": 3}
    cols = []
    for i, name in enumerate(STAGES):
        col = [r for r in rows if r["stage"] == i]
        col.sort(key=lambda r: (order_flag[r["flag"]], r["due"] or "9999", r["customer"]))
        cols.append({"stage": name, "orders": col,
                     "red": sum(r["flag"] == "red" for r in col),
                     "alert": sum(r["flag"] == "alert" for r in col),
                     "green": sum(r["flag"] == "green" for r in col)})
    return {"columns": cols, "dachser_calls": api.calls, "no_answer": len(errors), "carried_over": skipped,
            "facts": facts, "checked_at": now.isoformat(),
            "pick": pick_view(pick_items, facts, now, api.calls, len(errors))}
