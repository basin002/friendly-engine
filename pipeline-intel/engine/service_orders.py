"""Read Salesforce service work orders and find sales leads in what the technicians wrote.

Standard library only. Input is a JSON list (Salesforce query result) or a CSV with the same field
names. Quotes are always the technician's own words, never rewritten.
"""
import csv, datetime as dt, io, json, re
from collections import defaultdict

NOTES = ("Description", "Service_Performed_Continued__c", "Service_Performed_2nd_Visit__c",
         "Service_Peformed_Additional_Visits__c",  # the misspelling is the real field name
         "Materials_Needed__c", "Parts_Information__c")
SIGNS = [(name, re.compile(rx, re.I)) for name, rx in (
    ("repair declined", r"decided (not to|to hold off)|hold(ing)? off on|not (going to|gonna) (fix|repair)|declin\w+ (the )?(repair|quote)|"
                        r"run (the )?machine as is|not worth (fixing|repairing|it)|does not want to (fix|repair)"),
    ("parts obsolete", r"\bobsolet|discontinued|no longer (made|available|support\w*|manufactur\w*)|beyond repair|not repairable"),
    ("machine leaving", r"decommission|\bdonor\b|scrapp?(ed|ing)? (the |this )?machine|sell(ing)? (the|this) machine|trad(e|ing)[- ]?in\b"),
    ("major part worn out", r"(spindle|ball ?screw|turcite|way)s? (?!actuator|motor|drive).{0,30}(needs? (to be )?replac|is bad|are bad|was bad|shot\b|worn out)|"
                            r"needs? (a )?(new|replacement) spindle"))]
REPAIRED = re.compile(r"\binstalled\b|\breplaced\b", re.I)
MACHINE_INSTALL = re.compile(r"install\w* (of )?(a )?(new |used )?machine|new install", re.I)


def clean(value):
    return re.sub(r"<[^>]+>", " ", str(value or "")).replace("\r", "").strip()


def serial(model):
    m = re.search(r"\b(?:S ?/? ?N|SERIAL)\b\W*([A-Z0-9][A-Z0-9-]{2,})", model.upper()) or re.search(r"\bSN([A-Z0-9-]{4,})", model.upper())
    return re.sub(r"[^A-Z0-9]", "", m[1]) if m else ""


def load(path):
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        text = f.read()
    rows = json.loads(text) if text.lstrip().startswith(("[", "{")) else list(csv.DictReader(io.StringIO(text)))
    if isinstance(rows, dict):
        rows = rows.get("records", [])
    out = []
    for r in rows:
        account = clean(r.get("Account.Name") or (r.get("Account") or {}).get("Name"))
        if not account or r.get("Status") == "Canceled":
            continue
        out.append(dict(id=str(r.get("WorkOrderNumber", "")).lstrip("0"), account=account, status=clean(r.get("Status")),
                        date=clean(r.get("StartDate") or r.get("CreatedDate"))[:10], machine=clean(r.get("Machine_Model__c")),
                        serial=serial(clean(r.get("Machine_Model__c"))), subject=clean(r.get("Subject")),
                        hours=float(r.get("Total_Service_Hours__c") or 0), notes="\n".join(filter(None, (clean(r.get(k)) for k in NOTES)))))
    return sorted(out, key=lambda o: o["date"])


def last_words(order):
    lines = [s.strip(" -") for s in order["notes"].split("\n") if len(s.strip(" -")) > 3]
    return lines[-1][:300] if lines else ""


def leads(orders, today, same, best, latest, known, arrivals):
    """arrivals: [dict(customer, job, date, brands)] of other brands' machines our crews placed."""
    ago = lambda days: (dt.date.fromisoformat(today) - dt.timedelta(days=days)).isoformat()
    by, machines, out = defaultdict(list), defaultdict(list), []
    for o in orders:
        by[o["account"]].append(o)

    def add(signal, account, os, quote=None, **more):
        # An open deal is shown, not used to hide the lead: a saw quote does not cover a failing mill.
        deals = [dict(opp=d["opp"], amount=d["amount"], owner=d["owner"]) for d in best(account, latest, "account")[1]]
        out.append(dict(signal=signal, account=account, tracked=bool(best(account, known, "n")[1]), deals=deals, machine=os[-1]["machine"],
                        orders=[o["id"] for o in os], hours=sum(o["hours"] for o in os), last=os[-1]["date"], quote=quote, **more))

    for o in orders:
        if o["date"] < ago(365) or MACHINE_INSTALL.search(o["subject"]):
            continue
        if o["serial"]:
            machines[o["account"], o["serial"]].append(o)
        lines = o["notes"].split("\n")
        for i, line in enumerate(lines):
            sign = next((n for n, rx in SIGNS if rx.search(line)), None)
            if sign == "major part worn out" and any(REPAIRED.search(l) for l in lines[i + 1:]):
                continue  # the same order says it was put right
            if sign:
                add("tech-note", o["account"], [o], line.strip(" -")[:300], sign=sign)
                break
    for (account, number), os in machines.items():
        if len(os) >= 4 or len(os) >= 2 and sum(o["hours"] for o in os) >= 15:
            ever = [o for o in by[account] if o["serial"] == number]
            add("repeat-repair", account, os, orders_ever=len(ever), hours_ever=sum(o["hours"] for o in ever))
    for account, os in by.items():
        hours = sum(o["hours"] for o in os)
        if hours < 20 or os[-1]["date"] >= ago(365) or re.search(r"\bclosed\b", account, re.I):
            continue
        # The same customer can sit under two account names, so use the newest order from any of them.
        newest = max(v[-1]["date"] for a, v in by.items() if a == account or same(a, account))
        if newest >= ago(365):
            continue
        kind, came = best(account, [a for a in arrivals if a["date"] > newest], "customer")
        if came:
            add("stopped-calling-and-buying", account, os, last_words(os[-1]), match=kind,
                arrivals=[dict(job=a["job"], date=a["date"], brands=a["brands"]) for a in came])
        elif hours >= 40 and newest < ago(540):
            add("stopped-calling", account, os, last_words(os[-1]))
    rank = ["stopped-calling-and-buying", "tech-note", "repeat-repair", "stopped-calling"]
    return sorted(out, key=lambda s: (rank.index(s["signal"]), s["tracked"], bool(s["deals"]), -s["hours"]))


def to_markdown(found):
    o = []
    for name in ("stopped-calling-and-buying", "tech-note", "repeat-repair", "stopped-calling"):
        rows = [s for s in found if s["signal"] == name]
        o += [f"## {name} ({len(rows)})", ""]
        for s in rows:
            ids = ", ".join(s["orders"][-6:]) + (f" (last 6 of {len(s['orders'])})" if len(s["orders"]) > 6 else "")
            came = "; ".join(f"job {a['job']} {a['date']} {'/'.join(a['brands'])}" for a in s.get("arrivals", []))
            o.append(f"- {'[tracked] ' if s['tracked'] else ''}**{s['account']}** | {s['machine']} | orders {ids} | {s['hours']:g} h | last {s['last']}"
                     + (f" | all time {s['orders_ever']} orders, {s['hours_ever']:g} h" if "hours_ever" in s else "")
                     + (f" | {s['sign']}" if s.get("sign") else "") + (f" | {came} ({s['match']})" if came else "")
                     + "".join(f" | open deal: {d['opp']} ({d['owner']})" for d in s["deals"]) + (f" | \"{s['quote']}\"" if s["quote"] else ""))
        o.append("")
    return "\n".join(o)
