#!/usr/bin/env python3
"""Match rigging jobs against the machine-tool pipeline and list what needs a sales call.

Standard library only. Reads local files, writes a report, contacts nothing.

  python3 rigging_watch.py --feed TODAY.csv [--feed OLDER.csv ...] \
      --pipeline 2026-12-13.csv --pipeline 2026-12-20.csv \
      [--history Jobs.csv] [--accounts unified_account_index.csv] \
      [--known names_already_tracked.txt] [--service work_orders.json] [--since 2025-10-01] [--today 2026-12-22] --out report

  --feed      Actsoft "Machine_Tool_Lead_engine.csv" email attachments, any number, any order
  --pipeline  Salesforce "Pipeline by Rep & Stage" exports, oldest first (file name = snapshot date)
  --history   full job history from Drive
  --accounts  Salesforce account index from Drive (last touch, won/lost, service calls)
  --known     one account name per line; matches are labelled "already tracked", not hidden
  --service   Salesforce service work orders with the technicians' notes (JSON or CSV)

Writes report.json and report.md. Every match is a candidate: "fuzzy" name matches must be
checked by a person before anyone calls a customer. See README.md in this folder.
"""
import argparse, csv, datetime as dt, io, json, os, re
from collections import Counter, defaultdict

import service_orders

csv.field_size_limit(10 ** 9)

# Brands Source sells or quotes. A machine from one of these arriving is probably our own sale.
OURS = "HYUNDAI WIA YCM ENSHU SENFENG TCI COSEN SPINNER HANWHA NIIGATA KOIKE WYSONG TAKAMAZ SUPERTEC".split()
# Brands sold by someone else. "STAR", "INDEX" etc. are matched as whole words only.
THEIRS = ("HAAS|MAZAK|DOOSAN|DN SOLUTIONS|DNM|PUMA|OKUMA|MAKINO|DMG|MORI|NAKAMURA|CITIZEN|STAR|TSUGAMI|HURCO|FANUC|"
          "ROBODRILL|BROTHER|KITAMURA|MATSUURA|HERMLE|GROB|TRUMPF|AMADA|BYSTRONIC|LVD|CINCINNATI|ACCURPRESS|"
          "MITSUBISHI|SODICK|TORNOS|INDEX|EMAG|TOYODA|HWACHEON|LEADWELL|AWEA|MIYANO|OKK|STUDER|OKAMOTO|HYDMECH|"
          "PRIMA|SALVAGNINI|DURMA|SAFAN").split("|")
ARRIVES = re.compile(r"\b(off ?-?load|unload|deliver|uncrate|incoming)", re.I)
LEAVES = re.compile(r"scrap ?yard|for scrap|\bscrap (out|machine|truck|\d)|deliver(ed)? to source|back to source", re.I)
# A machine collected from Source is our own sale, whatever the brand; one going back to Source is a removal.
OUR_SALE = re.compile(r"(pick ?up|picked up|deliver\w*)\b[^.]{0,60}\b(from|at) source\b", re.I)
# A sentence about a machine that is leaving, or only moving inside the building, says nothing about what arrived.
NOT_ARRIVING = re.compile(r"scrap|\bto source\b|in[- ]?house|internal move|rearrange|(?<!off[- ])\bload\b.*\b(onto|out)\b|\bload ?out\b", re.I)
# Dealers, freight brokers and our own companies: their jobs are not end-customer buying signals.
NOT_CUSTOMERS = re.compile(r"PRODUCTIVITY|ELLISON|SOURCE MACH|R&R|AUCTION|MACHINERY SALES|TRUCKING|LOGISTIC|"
                           r"FREIGHT|TRANSPORT|MILLWRIGHT|CRATING|FACILITY BILLING|SPINNER NORTH", re.I)
LEGAL = set("INC LLC CO CORP CORPORATION INCORPORATED COMPANY LTD THE AND OF".split())
GENERIC = LEGAL | set(
    "MFG MACHINE MACHINING TOOL TOOLING ENGINEERING INDUSTRIES INDUSTRIAL PRODUCTS PRODUCT PRECISION SYSTEMS METAL "
    "METALS FAB FABRICATION USA SERVICES SERVICE SOLUTIONS TECHNOLOGIES TECHNOLOGY GROUP PLASTICS CNC MACHINERY WORKS "
    "SHOP DIE SOURCE MIDWEST MINNESOTA NORTH AMERICA AMERICAN GENERAL CUSTOM TWIN CITY TEAM ADVANCED UNITED NORTHERN "
    "CENTRAL WISCONSIN DESIGN PRO CAST CASTING BROTHERS HYDRAULIC HYDRAULICS MEDICAL ALUMINUM STEEL ENTERPRISE DYNAMIC "
    "TRI ST MILL MID MAIN QUALITY TOTAL SUNRISE TRUE SPECIALTY STAMPING STAMPINGS STATE TEK WELDING".split())
# A machine type with no brand on the job. Only used where a Source deal is open or has just vanished.
UNBRANDED = re.compile(r"\b(laser|lathe|mill|press brake|machining center|new machine)\b", re.I)
SKIP_FIELDS = re.compile(r"Originator|Arrival|Outgoing Freight|Access Type|Door Size|Additional Work|Number of Machines|PPE", re.I)


def read_text(path):
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        return f.read()


def read_rows(path):
    return list(csv.DictReader(io.StringIO(read_text(path))))


def words(name):
    s = re.sub(r"\bMANUFACTURING\b", "MFG", name.upper().replace("&", " AND ").replace("'", ""))
    return [w for w in re.sub(r"[^A-Z0-9 ]", " ", s).split() if w not in LEGAL]


def match(a, b):
    """'exact', 'fuzzy' or None. Names made only of generic words need three words in common."""
    if "/" in a + b:  # Salesforce often stores "OLD NAME/ NEW NAME"
        kinds = [match(p, q) for p in a.split("/") for q in b.split("/")]
        return "exact" if "exact" in kinds else "fuzzy" if "fuzzy" in kinds else None
    x, y = words(a), words(b)
    if not x or not y:
        return None
    if x == y:
        return "exact"
    k = min(len(x), len(y))
    if k > 1 and x[:k] == y[:k]:  # a company and one of its plants
        return "fuzzy"
    dx, dy = ([w for w in z if w not in GENERIC and len(w) > 2] for z in (x, y))
    if dx and dy:
        return "fuzzy" if dx[0] == dy[0] else None
    n = min(3, max(len(x), len(y)))
    return "fuzzy" if not dx and not dy and n > 1 and x[:n] == y[:n] else None


def same(a, b):
    """Two account names for one customer: they must share a word that is not generic."""
    return bool(match(a, b) and set(words(a)) & set(words(b)) - GENERIC)


def best(name, rows, key):
    hits = [(match(name, r[key]), r) for r in rows]
    for kind in ("exact", "fuzzy"):
        found = [r for k, r in hits if k == kind]
        if found:
            return kind, found
    return None, []


def iso(text):
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", text or "")
    return f"{m[3]}-{int(m[1]):02d}-{int(m[2]):02d}" if m else (text or "")[:10]


def parse_feed(path):
    """Actsoft order report -> (jobs, truncation warning or None)."""
    jobs, cur, capped = [], None, None
    for raw in csv.reader(io.StringIO(read_text(path))):
        row = [c.strip() for c in raw if c.strip()]
        if "only able to show" in " ".join(row):
            capped = " ".join(row)
        if row == ["General information"]:
            cur = []
            jobs.append(cur)
        elif cur is not None and row:
            cur.append(row)
    out = []
    for rows in jobs:
        if not rows or "Job #" not in rows[0]:
            continue
        head = rows[0]
        k = head.index("Job #")
        j = dict(id=head[k + 1] if len(head) > k + 1 else "", customer=head[0], date="", status="", service="", scope="", crew="", lead="")
        section, field, scope = "general", "", []
        for r in rows[1:]:
            if r[0] == "Order history":
                break
            if r[0] in ("Service details", "Additional information"):
                section = "details"
            elif r[0] == "Service type:":
                j["service"] = r[1] if len(r) > 1 else ""
            elif r[0] == "Assigned user:" and "Start:" in r:
                j["date"] = iso(r[r.index("Start:") + 1]) if len(r) > r.index("Start:") + 1 else ""
            elif r[0] == "Current status:":
                j["status"] = r[1] if len(r) > 1 else ""
            elif r[0].startswith("Any Machine(s) to Get Rid of?") and r[-1] == "No":
                continue  # the label itself says "for Scrap or Sale"
            elif section == "details" and len(r) > 1 and not SKIP_FIELDS.search(r[0]):
                scope.append(f"{r[0]}: {' '.join(r[1:])}")
        j["scope"] = " ; ".join(scope)
        out.append(j)
    return out, capped


def load_history(path):
    return [dict(id=r["order_id"], customer=r["customer_name"], date=r["scheduled_start"][:10], status=r["workforce_status"],
                 service=r["service"], scope=r["scope"], crew=r["crew_work"], lead=r.get("mapped_lead", ""))
            for r in read_rows(path)]


def load_pipeline(path):
    out = []
    for r in read_rows(path):
        if not (r.get("Account Name") and r.get("Opportunity Name")):
            continue
        amt = re.sub(r"[^0-9.]", "", r.get("Amount") or "")
        out.append(dict(account=r["Account Name"], opp=r["Opportunity Name"], amount=float(amt) if amt else None,
                        prob=r.get("Probability (%)", ""), close=iso(r.get("Close Date")), stage=r.get("Stage", ""),
                        owner=r.get("Opportunity Owner", ""), next=(r.get("Next Step") or "").strip()))
    return out


def brands(text, names):
    return [b for b in names if re.search(rf"\b{re.escape(b)}\b", text.upper())]


def arrived(job, allow_unbranded=False):
    """Brands of another seller's machines this job put on the customer's floor."""
    text = ". ".join(s for s in re.split(r"[.;\n]", job["scope"] + ". " + job["crew"]) if not NOT_ARRIVING.search(s))
    if OUR_SALE.search(text) or not (ARRIVES.search(text) or job["service"].startswith("Incoming")):
        return []
    b = brands(text, THEIRS)
    if not b and allow_unbranded and not brands(text, OURS) and UNBRANDED.search(text):
        b = ["brand not on job"]
    return b


def pipeline_moves(snaps):
    """Week by week: which deals appeared, vanished or changed."""
    moves = []
    for (d0, a), (d1, b) in zip(snaps, snaps[1:]):
        x, y = ({(r["account"], r["opp"]): r for r in s} for s in (a, b))
        for k in sorted(x.keys() - y.keys()):
            moves.append(dict(kind="gone", between=[d0, d1], **x[k]))
        for k in sorted(y.keys() - x.keys()):
            moves.append(dict(kind="new", between=[d0, d1], **y[k]))
        for k in sorted(x.keys() & y.keys()):
            diff = {f: [x[k][f], y[k][f]] for f in ("amount", "prob", "close", "stage", "next", "owner") if x[k][f] != y[k][f]}
            if diff:
                moves.append(dict(kind="edited", between=[d0, d1], changes=diff, **y[k]))
    return moves


def build(a):
    today = a.today or dt.date.today().isoformat()
    jobs, health = {}, []
    if a.history:
        for j in load_history(a.history):
            jobs[j["id"]] = j
    for path in a.feed:
        rows, capped = parse_feed(path)
        health.append(dict(file=os.path.basename(path), jobs=len(rows), truncated=capped,
                           problem="no jobs in file" if not rows else "truncated by Actsoft" if capped else None))
        for j in rows:
            old = jobs.get(j["id"])
            if old:
                j["crew"], j["lead"] = old["crew"], old["lead"]
            jobs[j["id"]] = j
    snaps = [(os.path.splitext(os.path.basename(p))[0], load_pipeline(p)) for p in a.pipeline]
    for d, s in snaps:
        if not s:
            health.append(dict(file=d, jobs=0, truncated=None, problem="empty pipeline export"))
    latest = snaps[-1][1] if snaps else []
    moves = pipeline_moves(snaps)
    accounts = read_rows(a.accounts) if a.accounts else []
    accounts = [r for r in accounts if r["Account ID / key"].startswith("001")]
    known = [dict(n=l.strip()) for l in read_text(a.known).splitlines()] if a.known else []

    by = defaultdict(list)
    for j in jobs.values():
        if j["status"] != "Cancelled" and j["date"] >= a.since and not NOT_CUSTOMERS.search(j["customer"]):
            by[j["customer"]].append(j)
    found = []
    for customer, js in sorted(by.items()):
        js.sort(key=lambda j: j["date"])
        kind, deals = best(customer, latest, "account")
        _, gone = best(customer, [m for m in moves if m["kind"] == "gone"], "account")
        came = [(j, b) for j in js for b in [arrived(j, bool(deals or gone))] if b]
        # Whole scrap/removal jobs only; LEAVES also catches machines handed to Source.
        left = [j for j in js if LEAVES.search(j["scope"])]
        if not came and not left:
            continue
        akind, acct = best(customer, accounts, "Account or plant")
        num = lambda f: sum(int(r[f] or 0) for r in acct)
        last_in = came[-1][0]["date"] if came else ""
        if came and gone:
            signal = "lost-deal"
        elif came and deals:
            signal = "competitor-machine-on-open-deal"
        elif came:
            signal = "competitor-machine-no-deal"
        elif left and not deals:
            signal = "machine-out-no-deal"
        else:
            continue
        found.append(dict(
            signal=signal, customer=customer,
            arrivals=[dict(job=j["id"], date=j["date"], status=j["status"], brands=b, scope=j["scope"][:300]) for j, b in came],
            removals=[dict(job=j["id"], date=j["date"], status=j["status"], scope=j["scope"][:300]) for j in left],
            crew_notes=[dict(job=j["id"], text=j["lead"]) for j in js if j["lead"]],
            upcoming=[j["id"] for j in js if j["date"] >= today and j["status"] not in ("Completed", "Complete")],
            deals=[dict(opp=d["opp"], amount=d["amount"], close=d["close"], stage=d["stage"], owner=d["owner"], match=kind) for d in deals],
            vanished=[dict(opp=g["opp"], amount=g["amount"], owner=g["owner"], between=g["between"]) for g in gone],
            account=dict(match=akind, names=[r["Account or plant"] for r in acct], last_touch=max((r["Latest recorded touch"] or "" for r in acct), default=""),
                         won=num("Won deals"), lost=num("Lost deals"), service_this_year=num("Service 2026")) if acct else None,
            tracked=bool(best(customer, known, "n")[1]),
            score=(4 if signal != "machine-out-no-deal" else 2) + min(len(came), 4) + (3 if any(j["date"] >= today for j, _ in came) else 0)
                  + (2 if last_in >= (dt.date.fromisoformat(today) - dt.timedelta(days=60)).isoformat() else 0) + (2 if left else 0)))
    found.sort(key=lambda f: (f["tracked"], -f["score"], f["customer"]))
    # Service customers we keep running with nothing open: no rigging job needed.
    quiet = []
    for r in accounts:
        if int(r["Service 2026"] or 0) >= 8 and not best(r["Account or plant"], latest, "account")[1]:
            quiet.append(dict(account=r["Account or plant"], calls_this_year=int(r["Service 2026"]), calls_ever=int(r["Service all"] or 0),
                              won=r["Won deals"], lost=r["Lost deals"], last_touch=r["Latest recorded touch"],
                              tracked=bool(best(r["Account or plant"], known, "n")[1])))
    quiet.sort(key=lambda q: (q["tracked"], -q["calls_this_year"]))
    service = []
    if a.service:
        orders = [o for o in service_orders.load(a.service) if not NOT_CUSTOMERS.search(o["account"])]
        newest = orders[-1]["date"] if orders else "never"
        stale = not orders or newest < (dt.date.fromisoformat(today) - dt.timedelta(days=10)).isoformat()
        health.append(dict(file=os.path.basename(a.service), jobs=len(orders), truncated=None,
                           problem=f"technician notes stop at {newest}" if stale else None))
        placed = [dict(customer=j["customer"], job=j["id"], date=j["date"], brands=b) for j in jobs.values()
                  if j["status"] != "Cancelled" and j["date"] <= today and not NOT_CUSTOMERS.search(j["customer"]) for b in [arrived(j)] if b]
        service = service_orders.leads(orders, today, same, best, latest, known, sorted(placed, key=lambda p: p["date"]))
    late = [d for d in latest if d["close"] and d["close"] < today]
    return dict(today=today, health=health, jobs=len(jobs), pipeline=dict(deals=len(latest), total=sum(d["amount"] or 0 for d in latest),
                past_close=len(late), past_close_total=sum(d["amount"] or 0 for d in late)), moves=moves, signals=found, service_quiet=quiet, service=service)


def to_markdown(r):
    money = lambda v: "no amount" if v is None else f"${v:,.0f}"
    p, o = r["pipeline"], []
    o += [f"# Rigging watch {r['today']}", "", f"{r['jobs']} jobs, {p['deals']} open deals ({money(p['total'])}), "
          f"{p['past_close']} past their close date ({money(p['past_close_total'])}).", ""]
    bad = [h for h in r["health"] if h["problem"]]
    o += ["## Feed problems", ""] + ([f"- {h['file']}: {h['problem']}" for h in bad] or ["- none"]) + [""]
    c = Counter(m["kind"] for m in r["moves"])
    o += ["## Pipeline movement", "", f"{c['gone']} gone, {c['new']} new, {c['edited']} edited.", ""]
    o += [f"- {m['kind']}: {m['account']} | {m['opp']} | {money(m['amount'])} | {m['owner']} | {m['between'][0]} to {m['between'][1]}"
          + (f" | {m['changes']}" if m["kind"] == "edited" else "") for m in r["moves"]] + [""]
    for sig in ("lost-deal", "competitor-machine-on-open-deal", "competitor-machine-no-deal", "machine-out-no-deal"):
        rows = [f for f in r["signals"] if f["signal"] == sig]
        o += [f"## {sig} ({len(rows)})", ""]
        for f in rows:
            jobs = [f"{x['job']} {x['date']} {'/'.join(x['brands'])}" for x in f["arrivals"]] + [f"{x['job']} {x['date']} out" for x in f["removals"]]
            deal = "; ".join(f"{d['opp']} {money(d['amount'])} close {d['close']} ({d['match']})" for d in f["deals"]) or \
                   "; ".join(f"{g['opp']} {money(g['amount'])} gone {g['between'][0]} to {g['between'][1]}" for g in f["vanished"]) or "no deal"
            acct = f["account"]
            sf = f"last touch {acct['last_touch'] or 'none'}, won {acct['won']}, lost {acct['lost']} ({acct['match']})" if acct else "no Salesforce account found"
            o.append(f"- {'[tracked] ' if f['tracked'] else ''}**{f['customer']}** (score {f['score']}) | {', '.join(jobs)} | {deal} | {sf}")
        o.append("")
    o += [f"## service-quiet ({len(r['service_quiet'])})", ""]
    o += [f"- {'[tracked] ' if q['tracked'] else ''}**{q['account']}** | {q['calls_this_year']} calls this year, {q['calls_ever']} ever | last touch {q['last_touch'] or 'none'}" for q in r["service_quiet"]]
    o += ["", service_orders.to_markdown(r["service"])]
    return "\n".join(o) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for flag in ("--feed", "--pipeline"):
        ap.add_argument(flag, action="append", default=[], required=True)
    for flag in ("--history", "--accounts", "--known", "--service", "--today"):
        ap.add_argument(flag)
    ap.add_argument("--since", default=(dt.date.today() - dt.timedelta(days=450)).isoformat())
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    r = build(a)
    for ext, text in ((".json", json.dumps(r, indent=1)), (".md", to_markdown(r))):
        with open(a.out + ext, "w", encoding="utf-8") as f:
            f.write(text)
    print(f"{len(r['signals'])} signals, {len(r['service'])} service leads, {len(r['moves'])} pipeline moves, {sum(bool(h['problem']) for h in r['health'])} feed problems -> {a.out}.md")
    return r


if __name__ == "__main__":
    main()
