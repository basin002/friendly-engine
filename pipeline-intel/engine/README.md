# Rigging watch

Matches rigging jobs against the machine-tool pipeline and lists what needs a sales call.
Standard library Python, no network access, runs in a few seconds.

This repository is public. Keep customer data, exports and reports out of it: pass file paths from
a private folder and write `--out` there too. The tests use made-up names.

## Run

```
python3 rigging_watch.py --feed today.csv --history Jobs.csv \
  --pipeline 2026-12-13.csv --pipeline 2026-12-20.csv \
  --accounts unified_account_index.csv --known tracked.txt \
  --service work_orders.json --out /private/folder/report
python3 -m unittest
```

`--feed` is the daily Actsoft lead-generation CSV. `--pipeline` files are weekly Salesforce
exports, oldest first, named by date. `--history`, `--accounts`, `--known` and `--service` are optional.

## What it reports

| Signal | Meaning |
|---|---|
| `lost-deal` | A deal left the pipeline and another brand's machine arrived at that customer |
| `competitor-machine-on-open-deal` | A machine arrived while our deal is still open |
| `competitor-machine-no-deal` | Another brand's machine arrived and we have no deal |
| `machine-out-no-deal` | A machine was scrapped or sent to Source and we have no deal |
| `service-quiet` | Eight or more service calls this year and no open deal |

With `--service` it also reads what the service technicians wrote (`service_orders.py`):

| Signal | Meaning |
|---|---|
| `stopped-calling-and-buying` | 20+ service hours, no order in a year, and another brand's machine has arrived since. Shows the last thing the technician wrote |
| `tech-note` | In the last year a technician wrote that a repair was declined, a part is obsolete, a major part is worn out, or a machine is leaving |
| `repeat-repair` | One serial number with four or more orders in a year, or two or more totalling 15+ hours |
| `stopped-calling` | 40+ service hours in the past and nothing for 18 months |

An open deal is shown beside these signals and does not hide them.

It also lists pipeline changes between exports, and feeds that arrived empty or truncated.

## Getting the service orders

Salesforce report emails cut long notes short, so use a query. The misspelled field name is real.

```
SELECT WorkOrderNumber, Account.Name, Status, CreatedDate, StartDate, Machine_Model__c, Subject, Description,
  Service_Performed_Continued__c, Service_Performed_2nd_Visit__c, Service_Peformed_Additional_Visits__c,
  Materials_Needed__c, Parts_Information__c, Total_Service_Hours__c
FROM WorkOrder ORDER BY WorkOrderNumber DESC
```

Save the result as JSON or CSV. If the newest order is more than 10 days old, the report says so.

## Check before anyone calls

- Results are candidates. Read the job before acting on one, especially a `fuzzy` name match.
- `brand not on job` means a machine arrived but the job does not name it. It may be our own sale.
- A deal that left the export may have been won, lost or deleted. The export does not say which.
- Read the whole service order before quoting a technician: a later line may say it was fixed.
- Rigging for our own sales is often booked under Source, not the end customer, so search the job text too.
- An arrival can be a used machine or a transfer between two of the customer's own sites.
- Brands Source sells are listed in `OURS`, and other brands in `THEIRS`. Keep both current.
