# Rigging watch

Matches rigging jobs against the machine-tool pipeline and lists what needs a sales call.
Standard library Python, no network access, runs in a few seconds.

This repository is public. Keep customer data, exports and reports out of it: pass file paths from
a private folder and write `--out` there too. The tests use made-up names.

## Run

```
python3 rigging_watch.py --feed today.csv --history Jobs.csv \
  --pipeline 2026-12-13.csv --pipeline 2026-12-20.csv \
  --accounts unified_account_index.csv --known tracked.txt --out /private/folder/report
python3 -m unittest
```

`--feed` is the daily Actsoft lead-generation CSV. `--pipeline` files are weekly Salesforce
exports, oldest first, named by date. `--history`, `--accounts` and `--known` are optional.

## What it reports

| Signal | Meaning |
|---|---|
| `lost-deal` | A deal left the pipeline and another brand's machine arrived at that customer |
| `competitor-machine-on-open-deal` | A machine arrived while our deal is still open |
| `competitor-machine-no-deal` | Another brand's machine arrived and we have no deal |
| `machine-out-no-deal` | A machine was scrapped or sent to Source and we have no deal |
| `service-quiet` | Eight or more service calls this year and no open deal |

It also lists pipeline changes between exports, and feeds that arrived empty or truncated.

## Check before anyone calls

- Results are candidates. Read the job before acting on one, especially a `fuzzy` name match.
- `brand not on job` means a machine arrived but the job does not name it. It may be our own sale.
- A deal that left the export may have been won, lost or deleted. The export does not say which.
- An arrival can be a used machine or a transfer between two of the customer's own sites.
- Brands Source sells are listed in `OURS`, and other brands in `THEIRS`. Keep both current.
