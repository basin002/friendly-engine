"""Made-up names only. Run: python3 -m unittest -v (from this folder)."""
import json, os, tempfile, unittest
import rigging_watch as rw

JOB = '''General information
{c},,Job #,{i}
Service type:,{s}
Address:
1 Example Rd
Assigned user:,Crew A,Start:,{d} 6:00 AM
Current status:,{st},End:,{d} 8:00 AM
Service details
Description of Work to be Completed,{t}
Any Machine(s) to Get Rid of? (for Scrap or Sale),{g}
Order history
New,1/1/2026 7:00:00 AM
'''
HEAD = "Account Name,Opportunity Name,Amount,Probability (%),Close Date,Next Step,Opportunity Owner,Stage\n"


def job(c, i, t, d="12/8/2026", s="Rigging Service", st="Completed", g="No"):
    return JOB.format(c=c, i=i, t=t, d=d, s=s, st=st, g=g)


class Watch(unittest.TestCase):
    def run_watch(self, jobs, old, new, extra=()):
        with tempfile.TemporaryDirectory() as t:
            def put(n, x):
                p = os.path.join(t, n)
                with open(p, "w") as f:
                    f.write(x)
                return p
            args = ["--feed", put("feed.csv", "".join(jobs)), "--pipeline", put("2026-12-13.csv", HEAD + old),
                    "--pipeline", put("2026-12-20.csv", HEAD + new), "--since", "2025-10-01", "--today", "2026-12-22",
                    "--out", os.path.join(t, "r"), *extra]
            r = rw.main(args)
            self.assertTrue(rw.read_text(os.path.join(t, "r.md")).startswith("# Rigging watch"))
            return r

    def service(self, orders, jobs=(), pipeline=""):
        """orders: (account, id, date, machine, subject, hours, note)"""
        rows = [{"Account.Name": a, "WorkOrderNumber": f"0000{i}", "StartDate": d, "Machine_Model__c": m, "Subject": s, "Total_Service_Hours__c": h,
                 "Status": "Closed", "Service_Peformed_Additional_Visits__c": n} for a, i, d, m, s, h, n in orders]
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "orders.json")
            with open(p, "w") as f:
                json.dump(rows, f)
            r = self.run_watch(list(jobs) or [job("VOLE CO", "1", "x")], pipeline, pipeline, ("--service", p))
        return r, {(s["signal"], s["account"]): s for s in r["service"]}

    def sig(self, r):
        return {f["customer"]: f["signal"] for f in r["signals"]}

    def test_deal_vanishes_and_competitor_machine_arrives(self):
        r = self.run_watch([job("ZEBRA WORKS INC.", "1", "Unload and place Haas VR8")], "Zebra Works,5-axis,798000.00,25,12/31/2026,call,Rep,Discovery\n", "")
        self.assertEqual(self.sig(r), {"ZEBRA WORKS INC.": "lost-deal"})
        self.assertEqual(r["moves"][0]["kind"], "gone")

    def test_open_deal_unbranded_and_no_deal(self):
        row = "Yak Mfg,Lathe,100000.00,50,12/31/2026,,Rep,Create Quote\n"
        r = self.run_watch([job("YAK MANUFACTURING", "1", "Offload new lathe from a road truck"), job("XENON TOOL", "2", "Offload Mazak"),
                            job("WALRUS TOOL", "3", "Offload new lathe from a road truck")], row, row)
        self.assertEqual(self.sig(r), {"YAK MANUFACTURING": "competitor-machine-on-open-deal", "XENON TOOL": "competitor-machine-no-deal"})

    def test_our_brand_is_not_a_competitor(self):
        jobs = [job("XENON TOOL", "2", "Offload Hyundai Wia lathe"), job("VOLE CO", "3", "Pick up Doosan from Source. Deliver and place as directed")]
        self.assertEqual(self.sig(self.run_watch(jobs, "", "")), {})

    def test_brand_must_be_the_machine_that_arrives(self):
        r = self.run_watch([job("VOLE CO", "1", "Offload a compressor. Move 2 Haas mills in house. Load Mazak onto a road truck"),
                            job("UMBRA CO", "2", "Pick up 1 Doosan 500 and deliver to the scrap yard"),
                            job("XENON TOOL", "3", "Offload new Haas. Remove 1 machine and deliver to the scrap yard")], "", "")
        self.assertEqual(self.sig(r), {"UMBRA CO": "machine-out-no-deal", "XENON TOOL": "competitor-machine-no-deal"})

    def test_scrap_label_is_not_a_scrap_job(self):
        r = self.run_watch([job("VOLE CO", "1", "Move a compressor in house"), job("UMBRA CO", "2", "Take 1 mill to the scrap yard", g="Yes")], "", "")
        self.assertEqual(self.sig(r), {"UMBRA CO": "machine-out-no-deal"})

    def test_truncated_and_empty_feeds_are_reported(self):
        r = self.run_watch(['"Due to the amount of images, we are only able to show 88 records."\n', job("VOLE CO", "1", "x")], "", "")
        self.assertEqual(r["health"][0]["problem"], "truncated by Actsoft")
        self.assertEqual(self.run_watch(["Order report\n"], "", "")["health"][0]["problem"], "no jobs in file")

    def test_edit_is_seen(self):
        a = "Yak Mfg,Lathe,100000.00,50,12/31/2026,,Rep,Create Quote\n"
        m = self.run_watch([job("VOLE CO", "1", "x")], a, a.replace("12/31/2026", "1/29/2027"))["moves"]
        self.assertEqual([(x["kind"], x["changes"]) for x in m], [("edited", {"close": ["2026-12-31", "2027-01-29"]})])

    def test_names(self):
        for a, b, want in [("ZEBRA WORKS INC.", "Zebra Works", "exact"), ("Old Shop/ ZEBRA WORKS", "ZEBRA WORKS", "exact"),
                           ("NORTH CENTRAL METAL & MFG", "Metal of Minnesota", None), ("TWIN CITY ZEBRA", "TWIN CITY YAK", None),
                           ("CENTRAL TOOL", "CENTRAL TOOL - EXAMPLEVILLE", "fuzzy"), ("Q-TEK", "Z-TEK INTERNATIONAL", None),
                           ("TRUE NORTH TOOL", "True Position Mfg", None), ("ZEBRA WORKS", "ZEBRA TOOL", "fuzzy")]:
            self.assertEqual(rw.match(a, b), want, (a, b))

    def test_stopped_calling_then_bought_another_brand(self):
        orders = [("Zebra Works, Inc.", 1, "2024-02-26", "L5000", "Install of new machine", "31", "Installed"),
                  ("Zebra Works, Inc.", 2, "2024-04-23", "L5000", "turret", "6", "<p>loaded ladder.</p>\nturret problem came back.")]
        _, s = self.service(orders, [job("ZEBRA WORKS", "9", "Offload Okuma from a road truck", d="3/2/2025")])
        lead = s["stopped-calling-and-buying", "Zebra Works, Inc."]
        self.assertEqual((lead["quote"], lead["hours"], lead["arrivals"][0]["job"]), ("turret problem came back.", 37, "9"))
        # still calling under a second account name: not lost
        _, s = self.service(orders + [("Zebra Works (Exampleville)", 3, "2026-11-02", "L5000", "belt", "1", "ok")],
                            [job("ZEBRA WORKS", "9", "Offload Okuma from a road truck", d="3/2/2025")])
        self.assertEqual(s, {})

    def test_generic_names_are_not_one_customer(self):
        self.assertFalse(rw.same("Precision Machine & Zebra", "PRECISION MACHINE YAK"))
        self.assertTrue(rw.same("Zebra Works, Inc.", "Zebra Works (Exampleville)"))

    def test_repeat_repair_counts_one_machine_and_shows_open_deal(self):
        orders = [("Yak Mfg", 1, "2026-01-19", "TV100 S/N: 0167", "Install new spindle", "8", "done"),
                  ("Yak Mfg", 2, "2026-07-14", "TV100  SN 0167", "Install new spindle", "8", "done"),
                  ("Xenon Tool", 3, "2026-01-19", "TV100 S/N: 0001", "a", "9", "done"), ("Xenon Tool", 4, "2026-02-19", "TV100 S/N: 0002", "b", "9", "done"),
                  ("Vole Co", 5, "2026-03-01", "A20 S/N: 0003", "Install used machine", "14", "done"), ("Vole Co", 6, "2026-03-09", "A20 S/N: 0003", "level", "4", "ok")]
        _, s = self.service(orders, pipeline="Yak Mfg,Saw,60000.00,50,12/31/2026,,Rep,Create Quote\n")
        self.assertEqual(list(s), [("repeat-repair", "Yak Mfg")])
        self.assertEqual(s["repeat-repair", "Yak Mfg"]["deals"][0]["opp"], "Saw")

    def test_technician_words_are_quoted_and_stale_notes_reported(self):
        r, s = self.service([("Yak Mfg", 1, "2026-06-01", "S-JR", "alarm", "2", "- Swapped power supply.\n- Cylinder is obsolete and is no longer available."),
                             ("Xenon Tool", 2, "2026-06-01", "S-JR", "alarm", "2", "Main spindle actuator was bad and replaced"),
                             ("Vole Co", 3, "2026-06-01", "KF5", "noise", "5", "Spindle needs replacement.\nInstalled new spindle.")])
        self.assertEqual(list(s), [("tech-note", "Yak Mfg")])
        self.assertEqual(s["tech-note", "Yak Mfg"]["quote"], "Cylinder is obsolete and is no longer available.")
        self.assertIn("technician notes stop at 2026-06-01", [h["problem"] for h in r["health"]])


if __name__ == "__main__":
    unittest.main()
