"""Generate the fully SYNTHETIC sample data in sample_data/.

Everything here is invented: names look like "Sample Voter 0001", addresses are
"Sample Street", and ZIP 99999. No real person is represented. Deliberate
problems are planted so the audits have something to find - see the comments.

Run:  python scripts/generate_sample_data.py
"""
from __future__ import annotations

import csv
import hashlib
import json
import random
from datetime import date, datetime, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "sample_data"
ELECTION = date(2026, 11, 3)
rng = random.Random(20261103)  # fixed seed -> identical files every run


def write(name: str, header: list[str], rows: list[list]) -> None:
    OUT.mkdir(exist_ok=True)
    with (OUT / name).open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def at(hour: int, minute: int = 0, second: int = 0, day: int = 0) -> str:
    return (datetime.combine(ELECTION, datetime.min.time()) + timedelta(days=day, hours=hour, minutes=minute, seconds=second)).isoformat()


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


# ---------------------------------------------------------------- voter roll
def voters() -> tuple[list[list], dict[str, list]]:
    rows: list[list] = []
    by_id: dict[str, list] = {}

    def add(vid, first, last, dob, addr, status="active", middle=""):
        row = [vid, first, middle, last, dob, addr, "Samplesville", "99999", status,
               date(rng.randint(1990, 2022), rng.randint(1, 12), rng.randint(1, 28)).isoformat()]
        rows.append(row)
        by_id.setdefault(vid, row)

    for i in range(1, 201):
        dob = date(rng.randint(1940, 2005), rng.randint(1, 12), rng.randint(1, 28)).isoformat()
        add(f"SV{i:05d}", "Sample", f"Voter {i:04d}", dob, f"{100 + i // 2} Sample Street")  # 2 per household
    # PLANTED: repeated voter ID
    add("SV00010", "Sample", "Voter 0910", "1980-02-02", "900 Sample Street")
    # PLANTED: same name+DOB as SV00020 under a new ID
    original = by_id["SV00020"]
    add("SV00901", original[1], original[3], original[4], "901 Sample Street")
    # PLANTED: under-age, impossibly old, missing DOB, missing last name
    add("SV00902", "Sample", "Voter 0902", "2015-05-05", "902 Sample Street")
    add("SV00903", "Sample", "Voter 0903", "1890-01-01", "903 Sample Street")
    add("SV00904", "Sample", "Voter 0904", "", "904 Sample Street")
    add("SV00905", "Sample", "", "1975-07-07", "905 Sample Street")
    # PLANTED: 9 registrants at one address (threshold is 6)
    for k in range(910, 919):
        add(f"SV{k:05d}", "Sample", f"Voter {k:04d}", f"19{50 + k % 40}-03-1{k % 9}", "1 Sample Care Home Way")
    # PLANTED: inactive voter
    add("SV00920", "Sample", "Voter 0920", "1966-06-06", "920 Sample Street", status="inactive")
    return rows, by_id


def main() -> None:
    roll, by_id = voters()
    write("voter_roll.csv", ["voter_id", "first_name", "middle_name", "last_name", "dob", "address", "city", "zip", "status", "registration_date"], roll)

    # ------------------------------------------------------------ check-ins
    checkins: list[list] = []
    chosen = [f"SV{i:05d}" for i in rng.sample(range(1, 201), 120)]
    chosen += ["SV00005"] if "SV00005" not in chosen else []
    chosen += ["SV00005"]            # PLANTED: checked in twice
    chosen += ["SV00920"]            # PLANTED: inactive voter checked in
    for n, vid in enumerate(chosen):
        r = by_id[vid]
        checkins.append([vid, r[1], r[3], r[4], at(7 + n // 12, (n * 5) % 60), f"P-0{1 + n % 3}", "in-person"])
    for k in (9001, 9002, 9003):     # PLANTED: not on the roll
        checkins.append([f"SV{k:05d}", "Sample", f"Voter {k:04d}", "1970-01-01", at(15, k % 60), "P-02", "in-person"])
    write("checkins.csv", ["voter_id", "first_name", "last_name", "dob", "checkin_time", "precinct_id", "method"], checkins)

    # ------------------------------------------------------ manifest + ballots
    manifest = [[f"B-00{k}", f"C-00{k}", f"P-0{1 + (k - 1) % 3}", 50] for k in range(1, 7)]
    write("manifest.csv", ["batch_id", "container_id", "precinct_id", "expected_count"], manifest)

    ballots: list[list] = []

    def ballot(batch: int, n: int, when: str, session: str, ballot_id: str | None = None, digest: str | None = None):
        bid = ballot_id or f"SAMPLE-B{batch:03d}-{n:04d}"
        ballots.append([bid, f"B-{batch:03d}", when, digest or sha(bid), f"SCANNER-{1 + batch % 2}", session])

    for batch in range(1, 8):
        start = datetime.combine(ELECTION, datetime.min.time()) + timedelta(hours=20 + batch // 3, minutes=(batch % 3) * 20)
        total = 3 if batch == 7 else 50          # PLANTED: B-007 is not on the manifest
        if batch == 5:
            total = 49                            # PLANTED: B-005 is one short
        for n in range(1, total + 1):
            when = (start + timedelta(seconds=10 * n)).isoformat()
            bid = None
            digest = None
            if batch == 2 and n == 7:
                bid = "SAMPLE-B001-0007"          # PLANTED: duplicate ballot ID (also counted in B-001)
            if batch == 5 and n == 3:
                digest = sha("SAMPLE-B001-0003")  # PLANTED: image identical to a B-001 ballot
            ballot(batch, n, when, f"S-B{batch}-1", bid, digest)
    for n in range(1, 6):                          # PLANTED: B-003 scanned a second time next morning (5 ballots)
        ballot(3, n, at(9, n, day=1), "S-B3-2", digest=sha(f"rescan-{n}"))
    write("ballots.csv", ["ballot_id", "batch_id", "scan_time", "image_hash", "scanner_id", "scan_session"], ballots)

    # --------------------------------------------------------------- custody
    header = ["container_id", "from_party", "to_party", "event_time", "location", "seal_number", "received_seal_number",
              "seal_replaced", "releaser_signature", "receiver_signature", "witness_names", "container_count", "notes"]
    ev: list[list] = []

    def chain(k: int, parties: list[str], times: list[str], count=50):
        seal = f"S-{1000 + k}"
        for i in range(len(parties) - 1):
            ev.append([f"C-00{k}", parties[i], parties[i + 1], times[i], f"Handoff {i + 1}", seal, seal, "",
                       f"{parties[i]} (signed)", f"{parties[i + 1]} (signed)", "Sample Witness A", count, ""])

    chain(1, ["Precinct P-01 Judges", "Sample Courier A", "Central Count Intake", "County Archive"],
          [at(19, 30), at(20, 10), at(22, 0)])                       # clean chain
    chain(2, ["Precinct P-02 Judges", "Sample Courier B", "Central Count Intake"], [at(19, 40), at(20, 20)])
    ev[-1][1] = "Unknown Person"                                     # PLANTED: custody gap (hand-off by someone who never received it)
    chain(3, ["Precinct P-03 Judges", "Sample Courier C", "Central Count Intake"], [at(19, 45), at(20, 30)])
    ev[-1][6] = "S-3999"                                             # PLANTED: seal mismatch within a transfer
    chain(4, ["Precinct P-01 Judges", "Sample Courier A", "Central Count Intake"], [at(19, 50), at(20, 40)])
    ev[-1][9] = ""                                                   # PLANTED: receiver did not sign
    ev[-1][11] = 48                                                  # PLANTED: count changed 50 -> 48
    chain(5, ["Precinct P-02 Judges", "Sample Courier B", "Central Count Intake", "County Archive"],
          [at(20, 0), at(19, 15), at(4, 30, day=1)])                 # PLANTED: time order violation, then an 9+ hour gap
    # (C-006 has NO custody records: PLANTED)
    write("custody_events.csv", header, ev)

    # -------------------------------------------------------------- precincts
    write("precincts.csv", ["precinct_id", "name"], [["P-01", "Sample Precinct One"], ["P-02", "Sample Precinct Two"], ["P-03", "Sample Precinct Three"]])

    # ---------------------------------------------------- checklist completions
    checklists = json.loads((OUT.parent / "config" / "checklists.json").read_text(encoding="utf-8"))["checklists"]
    due = {i["id"]: i["due"] for cl in checklists for i in cl["items"]}
    comp: list[list] = []

    def done(pid: str, item: str, worker: str, minutes_after_due: int = -5):
        hh, mm = (int(x) for x in due[item].split(":"))
        when = datetime.combine(ELECTION, datetime.min.time()) + timedelta(hours=hh, minutes=mm + minutes_after_due)
        comp.append([pid, item, worker, when.isoformat(timespec="minutes"), ""])

    for item in due:                                  # P-01: everything on time
        done("P-01", item, "Sample Worker 1")
    for item in due:                                  # P-02: a late item and gaps
        if item in ("day-02", "close-04", "close-05"):
            continue                                  # PLANTED: required items never completed
        done("P-02", item, "Sample Worker 2", 40 if item == "open-03" else -5)   # PLANTED: open-03 is 40 min late
    for item in due:                                  # P-03: skipped the closing checklist entirely
        if item.startswith("close") or item == "open-06":
            continue
        done("P-03", item, "Sample Worker 3")
    write("checklist_completions.csv", ["precinct_id", "item_id", "worker_name", "completed_at", "notes"], comp)

    # ------------------------------------------------------------- observers
    write("count_sessions.csv", ["location", "start_time", "end_time", "description"], [
        ["Central Count Room", at(20, 0), at(23, 30), "Central tabulation of absentee and precinct ballots"],
        ["Precinct P-02 Count", at(20, 0), at(21, 30), "Precinct close-out count"],
    ])
    loc = "Central Count Room"
    write("observer_events.csv",
          ["event_time", "observer_name", "affiliation", "location", "event_type", "stated_reason", "official_name", "witness_name", "notes"], [
        [at(20, 0), "Observer Sample Alice", "Sample Party A", loc, "arrival", "", "", "", ""],
        [at(21, 0), "Observer Sample Alice", "Sample Party A", loc, "departure", "", "", "", ""],
        # PLANTED: denial during a count, with no witness
        [at(22, 0), "Observer Sample Dana", "Sample Party B", loc, "access_denied", "room at capacity", "Official Sample Lee", "", ""],
        [at(22, 15), "Observer Sample Bob", "Sample Party A", loc, "arrival", "", "", "", "never recorded leaving"],
        [at(22, 30), "Observer Sample Dana", "Sample Party B", loc, "restricted_distance", "kept behind tape, 30 ft from tables", "Official Sample Lee", "Clerk Sample Ray", ""],
    ])
    print(f"Wrote synthetic sample data to {OUT}")


if __name__ == "__main__":
    main()
