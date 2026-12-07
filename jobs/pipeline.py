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
                              green = all match: the invoice just needs sending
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
        """Dachser delivery orders for this reference: [{id, status, delivery}]"""
        code, body = self._get(self.k[wh]["status"], "/rest/v2/deliveryorderstatus", {"reference-number1": ref})
        out = []
        for x in body.get("deliveryOrders") or []:
            st = sorted(x.get("status") or [], key=lambda s: s.get("statusSequence") or 99)
            ev = (st[0].get("event") or {}) if st else {}
            out.append({"id": x.get("id"), "code": ev.get("code", ""),
                        "delivery": str(x.get("deliveryDate", ""))[:10]})
        return out

    def notes(self, wh, ref):
        """Delivery notes: {delivery order id: [pdf bytes]}"""
        code, body = self._get(self.k[wh]["notes"], "/rest/v2/deliverynotes", {"reference-number1": ref})
        out = {}
        for x in body.get("deliveryOrders") or []:
            docs = [base64.b64decode(d["fileContentBase64"]) for d in x.get("documents") or []
                    if d.get("fileContentBase64")]
            if docs:
                out[x.get("id")] = docs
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


def refs_of(order):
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


# ----------------------------- open orders ---------------------------------
def dachser_side(api, order):
    """Find the Dachser delivery order, its note lines and shipment state for one TraceLink order."""
    refs = refs_of(order)
    res = {"warehouse": "", "do": "", "ref": "", "note": None, "ship": None, "ship_text": ""}
    if not refs:
        return res
    for wh in warehouses_for(order.get("state")):
        for ref in refs:
            dos = api.delivery_orders(wh, ref)
            if not dos:
                continue
            res.update(warehouse=wh, ref=ref, do=dos[0]["id"])
            notes = api.notes(wh, ref)
            if notes:
                pick = res["do"] if res["do"] in notes else next(iter(notes))
                res["do"] = pick
                res["note"] = note_lines(notes[pick])
                res["ship"], res["ship_text"] = shipment_state(api.history(wh, ref))
            return res
    return res


def open_row(order, names, genobj, api):
    customer = customer_of(order, names)
    row = {"order": order["number"], "customer": customer, "po": str(order.get("name") or "").strip(),
           "due": str(order.get("deadline_date") or order.get("start_date") or "")[:10],
           "warehouse": "", "stage": 0, "flag": "", "why": ""}
    ds = dachser_side(api, order)
    row["warehouse"] = ds["warehouse"]
    if not ds["do"]:
        return row
    row["stage"] = 1
    if ds["note"] is None:
        return row
    picked = picked_lines(genobj)
    diffs = compare(ds["note"], {a: p for a, (p, _) in picked.items() if p or a in ds["note"]}, "note", "picked")
    row["stage"] = 3 if ds["ship"] == "delivered" else 2
    if ds["ship"] == "cancelled":
        row["why"] = ds["ship_text"]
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


def invoice_row(draft, tl_order, genobj, api, names):
    n = str(draft.get("draftInvoiceNumber"))
    heading = str((draft.get("notes") or {}).get("heading") or "").strip()
    customer = str((draft.get("recipient") or {}).get("name") or "")
    row = {"order": n, "customer": customer, "po": heading, "due": str(draft.get("date") or "")[:10],
           "warehouse": "", "stage": 3, "flag": "", "why": "",
           "invoice": f'{fnum(draft.get("netAmount")):,.2f} {draft.get("currency", "")}'}
    inv, zero = invoice_lines(draft)
    problems = []
    if not tl_order:
        problems.append("no TraceLink order")
    else:
        row["customer"] = customer_of(tl_order, names) or customer
        row["po"] = str(tl_order.get("name") or "").strip() or heading
        picked = {a: p for a, (p, _) in picked_lines(genobj).items() if p}
        problems += [f"invoice vs pick - {x}" for x in compare(inv, picked, "invoice", "picked")]
        ds = dachser_side(api, tl_order)
        row["warehouse"] = ds["warehouse"]
        if ds["note"] is not None:
            problems += [f"invoice vs note - {x}" for x in compare(inv, ds["note"], "invoice", "note")]
        elif ds["do"] == "":
            row["why"] = "No Dachser delivery note found"
    if zero:
        problems.append("price 0 on the invoice")
    if problems:
        row["flag"] = "alert"
        row["why"] = "; ".join(problems[:3]) + (f" (+{len(problems) - 3} more)" if len(problems) > 3 else "")
    else:
        row["flag"] = "green"
        row["why"] = row["why"] or "Invoice = pick = delivery note: ready to send"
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
def build(tl, econ, orders, names, genobj_of, collection, api=None, now_utc=None, prev=None):
    """orders: open TraceLink sales orders (locked=0). prev: last run's payload (rows reused for
    orders this run has no time for). Returns the dashboard payload."""
    api = api or DachserApi()
    t0 = time.time()
    prev_rows = {r["order"]: r for c in (prev or {}).get("columns", []) for r in c.get("orders", [])}
    checked_at = (prev or {}).get("checked", {})                 # order -> ISO time last checked
    now = (now_utc or dt.datetime.now(dt.timezone.utc)).isoformat()
    rows, errors, carried = [], [], 0
    open_numbers = set()
    todo = []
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
    # draft invoices first (few, and what is ready to invoice matters most), then never checked,
    # then the longest since last check
    key = lambda t: (t[0] != "draft",
                     checked_at.get(str(t[1]["number"] if t[0] == "open" else t[1].get("draftInvoiceNumber")), ""))
    todo.sort(key=key)
    new_checked = {}
    for kind, x in todo:
        n = str(x["number"] if kind == "open" else x.get("draftInvoiceNumber"))
        if time.time() - t0 > BUDGET_S and n in prev_rows:
            rows.append(prev_rows[n]); new_checked[n] = checked_at.get(n, ""); carried += 1
            continue
        if time.time() - t0 > BUDGET_S and kind == "draft":
            rows.append(draft_stub(x)); carried += 1
            continue
        if time.time() - t0 > BUDGET_S and kind == "open":
            rows.append({"order": x["number"], "customer": customer_of(x, names),
                         "po": str(x.get("name") or "").strip(),
                         "due": str(x.get("deadline_date") or x.get("start_date") or "")[:10],
                         "warehouse": "", "stage": 0, "flag": "", "why": "", "pending": True})
            carried += 1
            continue
        try:
            if kind == "open":
                rows.append(open_row(x, names, genobj_of(x["order_id"]), api))
            else:
                detail = econ._get(f"https://restapi.e-conomic.com/invoices/drafts/{n}")
                found = tl.list_orders({"number": f"={n}", "order_group_id": "=129"})
                tl_order = found[0] if found else None
                if tl_order and str(tl_order.get("customer_id")) in SKIP_CUSTOMERS:
                    continue
                rows.append(invoice_row(detail, tl_order, genobj_of(tl_order["order_id"]) if tl_order else [],
                                        api, names))
            new_checked[n] = now
        except NoAnswer as e:
            errors.append(f"{n}: {e}")
            if n in prev_rows:
                rows.append(prev_rows[n]); new_checked[n] = checked_at.get(n, "")
            elif kind == "draft":
                rows.append(draft_stub(x))
    if rows and len(errors) > max(3, 0.25 * len(rows)):
        raise RuntimeError(f"Dachser did not answer for {len(errors)} orders (e.g. {errors[0]})")
    order_flag = {"red": 0, "alert": 1, "green": 2, "": 3}
    cols = []
    for i, name in enumerate(STAGES):
        col = [r for r in rows if r["stage"] == i]
        col.sort(key=lambda r: (order_flag[r["flag"]], r["due"] or "9999", r["customer"]))
        cols.append({"stage": name, "orders": col,
                     "red": sum(r["flag"] == "red" for r in col),
                     "alert": sum(r["flag"] == "alert" for r in col),
                     "green": sum(r["flag"] == "green" for r in col)})
    return {"columns": cols, "dachser_calls": api.calls, "no_answer": len(errors), "carried_over": carried,
            "checked": new_checked, "checked_at": now}
