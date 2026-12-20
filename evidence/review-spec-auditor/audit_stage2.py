#!/usr/bin/env python3
"""Independent stage-2 Exposure conformance audit (new clauses only).

Reuses the stage-1 audit helpers (audit_checks.py). Builds a clean image from a stage-2
folder, runs the new-clause checks: ecosystems and validation, per-ecosystem version order
(boundary checks through advisory ranges), yanks, freezes, slot counting, export/import,
dashboard markup. Browser checks live in dashboard_check.py.

Usage:
  python audit_stage2.py --repo <stage-2 dir> [--output file]
"""
from __future__ import annotations

import argparse
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, "/workspace/dark-factory-work/harness")
import audit_checks as A  # noqa: E402
from audit_checks import Client, Suite, key, FEED, SCANNER, OPS, MISSING  # noqa: E402
from harness import docker_driver as dd  # noqa: E402

# (ecosystem, older, newer): strictly older, strictly newer.
ORDER = [
    ("plain", "1.9.0", "1.10.0"),
    ("wren", "1.0.0-alpha", "1.0.0"),
    ("wren", "1.0.0-alpha.beta", "1.0.0-alpha.1"),  # spec: numeric id is newer than alphanumeric
    ("wren", "1.0.0-beta.2", "1.0.0-beta.11"),
    ("wren", "1.0.0-rc.1", "1.0.0"),
    ("heron", "9.0", "1!0.1"),
    ("heron", "1.0", "1.0.post1"),
    ("heron", "1.0.dev1", "1.0a1"),
    ("heron", "1.0a1", "1.0b1"),
    ("heron", "1.0rc1", "1.0"),
    ("crane", "1.0~rc1-1", "1.0-1"),
    ("crane", "1.0", "1.0-1"),
    ("crane", "1.0-1", "1.0.1-1"),
    ("crane", "1.0+dfsg.1", "1.0+dfsg.2"),
    ("crane", "1.0a", "1.0."),
]

# (ecosystem, a, b): the same version, written differently.
SAME = [
    ("wren", "1.0.0+a", "1.0.0+b"),
    ("heron", "1.0", "1.0.0"),
    ("crane", "1.02", "1.2"),
    ("crane", "0:1.0", "1.0"),
]


def eco_body(eco, pkg, version, **extra):
    body = {"package": pkg, "version": version, "day": 0}
    if eco is not None:
        body["ecosystem"] = eco
    body.update(extra)
    return body


def section_validation(S, c):
    A.must_reset(S, c)
    r, el, err = c.post("/releases", token=FEED, key=key(),
                        body=eco_body("rust", "libz", "1.0.0"))
    S.err("ecosystem.unknown_422", r, el, err, 422, "validation_failed")
    r, el, err = c.post("/releases", token=FEED, key=key(),
                        body=eco_body("wren", "libz", "1.0"))
    S.err("ecosystem.wren_bad_version_422", r, el, err, 422, "validation_failed")
    r, el, err = c.post("/releases", token=FEED, key=key(),
                        body=eco_body("heron", "libz", "1.0.0.0.0.0"))
    S.err("ecosystem.heron_six_numbers_422", r, el, err, 422, "validation_failed")
    r, el, err = c.post("/releases", token=FEED, key=key(),
                        body=eco_body("crane", "libz", "a1"))
    S.err("ecosystem.crane_no_leading_digit_422", r, el, err, 422, "validation_failed")
    r, el, err = c.post("/releases", token=FEED, key=key(),
                        body=eco_body("plain", "libz", "1." + "0" * 70))
    S.err("ecosystem.version_over_64_422", r, el, err, 422, "validation_failed")
    r, el, err = c.post("/releases", token=FEED, key=key(),
                        body=eco_body("plain", "libz", "01.0.0"))
    S.err("ecosystem.plain_leading_zero_422", r, el, err, 422, "validation_failed")
    r, el, err = c.get("/exposures", token=A.OPS, params={"ecosystem": "rust"})
    S.err("exposures.bad_ecosystem_422", r, el, err, 422, "validation_failed")
    r, el, err = c.get("/exposures", token=A.OPS, params={"ecosystem": "wren"})
    S.req("exposures.ecosystem_filter_ok", r, el, err, 200)


def section_versions(S, c):
    """Boundary check: strictly older is exposed under fixed=newer, newer is not."""
    for i, (eco, older, newer) in enumerate(ORDER):
        A.must_reset(S, c, A.fleet(deployments=2))
        name = f"order.{eco}.{older}<{newer}"
        r, el, err = c.post("/releases", token=FEED, key=key(),
                            body=eco_body(eco, "libz", older))
        r2, el2, err2 = c.post("/releases", token=FEED, key=key(),
                               body=eco_body(eco, "libz", newer))
        if r is None or r2 is None or r.status_code != 201 or r2.status_code != 201:
            S.check(name + ".release", False, f"{r and r.status_code} {r2 and r2.status_code}")
            continue
        r, el, err = c.post("/advisories", token=FEED, key=key(), body={
            "advisory_id": f"A{i}", "ecosystem": eco, "package": "libz",
            "ranges": [{"introduced": None, "fixed": newer}],
            "severity": 50, "likelihood": 50, "day": 0})
        S.check(name + ".advisory", r is not None and r.status_code == 201,
                f"{r and r.status_code} {r and r.text[:200]}")
        r, el, err = c.post("/deployments/d1/scans", token=SCANNER, key=key(), body={
            "day": 0, "packages": [{"ecosystem": eco, "package": "libz", "version": older}]})
        S.check(name + ".scan_older", r is not None and r.status_code == 200,
                f"{r and r.status_code} {r and r.text[:200]}")
        listed = c.get("/exposures", token=A.OPS)[0]
        rows = listed.json().get("exposures", []) if listed is not None else []
        S.check(name + ".older_exposed", len(rows) == 1,
                f"expected 1 exposure for older {older} under fixed {newer}, got {len(rows)}")
        r, el, err = c.post("/deployments/d2/scans", token=SCANNER, key=key(), body={
            "day": 0, "packages": [{"ecosystem": eco, "package": "libz", "version": newer}]})
        listed = c.get("/exposures", token=A.OPS)[0]
        rows = listed.json().get("exposures", []) if listed is not None else []
        d2 = [x for x in rows if x.get("deployment_id") == "d2"]
        S.check(name + ".newer_not_exposed", not d2,
                f"newer {newer} exposed under fixed {newer}: {d2}")


def section_same(S, c):
    for i, (eco, a, b) in enumerate(SAME):
        A.must_reset(S, c, A.fleet(deployments=2))
        name = f"same.{eco}.{a}={b}"
        c.post("/releases", token=FEED, key=key(), body=eco_body(eco, "libz", b))
        c.post("/advisories", token=FEED, key=key(), body={
            "advisory_id": f"S{i}", "ecosystem": eco, "package": "libz",
            "ranges": [{"introduced": None, "fixed": b}],
            "severity": 50, "likelihood": 50, "day": 0})
        r, el, err = c.post("/deployments/d1/scans", token=SCANNER, key=key(), body={
            "day": 0, "packages": [{"ecosystem": eco, "package": "libz", "version": a}]})
        listed = c.get("/exposures", token=A.OPS)[0]
        rows = listed.json().get("exposures", []) if listed is not None else []
        S.check(name, r is not None and r.status_code == 200 and not rows,
                f"equal versions should not be exposed, got {len(rows)} rows, scan "
                f"{r and r.status_code}")


def section_yanks(S, c):
    A.must_reset(S, c)
    c.post("/releases", token=FEED, key=key(), body=eco_body("heron", "libz", "1.0"))
    c.post("/releases", token=FEED, key=key(), body=eco_body("heron", "libz", "2.0"))
    c.post("/releases", token=FEED, key=key(), body=eco_body("heron", "libz", "2.1"))
    r, el, err = c.post("/yanks", token=FEED, key=key(),
                        body={"ecosystem": "heron", "package": "libz", "version": "2.0.0", "day": 9})
    body = S.ok_json("yank.ok", r, el, err, 200)
    if body is not None:
        y = body.get("yank", {})
        S.check("yank.names_released_text", y.get("version") == "2.0", f"got {y}")
    r, el, err = c.post("/yanks", token=FEED, key=key(),
                        body={"ecosystem": "heron", "package": "libz", "version": "2.0", "day": 9})
    S.err("yank.already_409", r, el, err, 409, "already_yanked")
    r, el, err = c.post("/yanks", token=FEED, key=key(),
                        body={"ecosystem": "heron", "package": "libz", "version": "9.9", "day": 9})
    S.err("yank.unknown_409", r, el, err, 409, "unknown_release")
    # A yanked release is not an upgrade target.
    c.post("/advisories", token=FEED, key=key(), body={
        "advisory_id": "Y1", "ecosystem": "heron", "package": "libz",
        "ranges": [{"introduced": None, "fixed": "2.1"}],
        "severity": 50, "likelihood": 50, "day": 0})
    c.post("/deployments/d1/scans", token=SCANNER, key=key(), body={
        "day": 0, "packages": [{"ecosystem": "heron", "package": "libz", "version": "1.0"}]})
    r, el, err = c.post("/plans", token=OPS, key=key(), body={"day": 10, "slots": 5})
    body = S.ok_json("yank.plan_ok", r, el, err, 201)
    if body is not None:
        ups = body.get("plan", {}).get("upgrades", [])
        bad = [u for u in ups if u.get("version") == "2.0"]
        S.check("yank.no_upgrade_to_yanked", not bad, f"upgrades to yanked 2.0: {bad}")


def section_freezes(S, c):
    A.must_reset(S, c)
    c.post("/releases", token=FEED, key=key(), body=eco_body(None, "libz", "1.1.0"))
    c.post("/advisories", token=FEED, key=key(), body={
        "advisory_id": "F1", "package": "libz",
        "ranges": [{"introduced": None, "fixed": "1.1.0"}],
        "severity": 50, "likelihood": 50, "day": 0})
    c.post("/deployments/d1/scans", token=SCANNER, key=key(), body={
        "day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]})
    r, el, err = c.post("/freezes", token=OPS, key=key(), body={
        "deployment_id": "d1", "from": 0, "until": 2, "day": 0})
    S.ok_json("freeze.created", r, el, err, 201)
    r, el, err = c.post("/freezes", token=OPS, key=key(), body={
        "deployment_id": "nope", "from": 0, "until": 2, "day": 0})
    S.err("freeze.unknown_404", r, el, err, 404, "not_found")
    r, el, err = c.post("/freezes", token=OPS, key=key(), body={
        "deployment_id": "d1", "from": 0, "until": 2, "day": 3})
    S.check("freeze.from_before_day_rejected", r is not None and 400 <= r.status_code < 500,
            f"from 0 before day 3 gave {r and r.status_code}")
    r, el, err = c.post("/plans", token=OPS, key=key(), body={"day": 1, "slots": 5})
    body = S.ok_json("freeze.plan_day1", r, el, err, 201)
    if body is not None:
        ups = [u for u in body.get("plan", {}).get("upgrades", []) if u.get("deployment_id") == "d1"]
        S.check("freeze.no_upgrade_on_frozen_day", not ups, f"d1 upgraded while frozen: {ups}")


def section_slots(S, c):
    # One heron upgrade to one version on four deployments takes one slot.
    A.must_reset(S, c, A.fleet(deployments=4))
    c.post("/releases", token=FEED, key=key(), body=eco_body("heron", "libz", "1.0"))
    c.post("/releases", token=FEED, key=key(), body=eco_body("heron", "libz", "2.0"))
    c.post("/advisories", token=FEED, key=key(), body={
        "advisory_id": "S1", "ecosystem": "heron", "package": "libz",
        "ranges": [{"introduced": None, "fixed": "2.0"}],
        "severity": 80, "likelihood": 100, "day": 0})
    for did in ("d1", "d2", "d3", "d4"):
        c.post(f"/deployments/{did}/scans", token=SCANNER, key=key(), body={
            "day": 0, "packages": [{"ecosystem": "heron", "package": "libz", "version": "1.0"}]})
    r, el, err = c.post("/plans", token=OPS, key=key(), body={"day": 0, "slots": 1})
    body = S.ok_json("slots.shared_plan", r, el, err, 201)
    if body is not None:
        ups = body.get("plan", {}).get("upgrades", [])
        S.check("slots.shared_one_slot_all_deployments",
                len(ups) == 4 and {u.get("version") for u in ups} == {"2.0"},
                f"upgrades with slots=1: {ups}")
    # Plain upgrades each take a slot of their own: slots=2 allows exactly two of three.
    A.must_reset(S, c, A.fleet(deployments=3))
    c.post("/releases", token=FEED, key=key(), body=eco_body(None, "tlib", "1.0.0"))
    c.post("/releases", token=FEED, key=key(), body=eco_body(None, "tlib", "1.1.0"))
    c.post("/advisories", token=FEED, key=key(), body={
        "advisory_id": "S2", "package": "tlib",
        "ranges": [{"introduced": None, "fixed": "1.1.0"}],
        "severity": 80, "likelihood": 100, "day": 0})
    for did in ("d1", "d2", "d3"):
        c.post(f"/deployments/{did}/scans", token=SCANNER, key=key(), body={
            "day": 0, "packages": [{"package": "tlib", "version": "1.0.0"}]})
    r, el, err = c.post("/plans", token=OPS, key=key(), body={"day": 0, "slots": 2})
    body = S.ok_json("slots.plain_plan", r, el, err, 201)
    if body is not None:
        ups = body.get("plan", {}).get("upgrades", [])
        S.check("slots.plain_each_own_slot", len(ups) == 2,
                f"plain upgrades with slots=2 (3 exposed): {len(ups)}")


def section_import(S, c):
    A.must_reset(S, c)
    c.post("/releases", token=FEED, key=key(), body=eco_body(None, "libz", "1.0.0"))
    r, el, err = c.get("/_test/export")
    if r is None or r.status_code != 200:
        S.check("import.export_200", False, f"{r and r.status_code}")
        return
    doc = r.json()
    A.must_reset(S, c)
    r, el, err = c.post("/_test/import", body=doc, key=None, timeout=10.0)
    S.check("import.stage1_export_204", r is not None and r.status_code == 204,
            f"{r and r.status_code} {r and r.text[:200]}")
    r, el, err = c.get("/exposures", token=A.OPS)
    S.check("import.state_restored", r is not None and r.status_code == 200, "")


def section_dashboard(S, c):
    r, el, err = c.get("/dashboard", key=None)
    S.check("dashboard.served_no_token", r is not None and r.status_code == 200,
            f"{r and r.status_code}")
    text = r.text if r is not None else ""
    for tid in ["dashboard-token", "dashboard-open", "dashboard-refresh", "dashboard-error",
                "summary-day", "summary-open-exposures", "summary-overdue",
                "summary-exploited-open", "summary-risk", "exposures-ecosystem", "exposures"]:
        S.check(f"dashboard.testid.{tid}", f'data-testid="{tid}"' in text, "missing")
    for needle in ['src="http', "src='http", 'href="http', "@import", "fonts.googleapis",
                   "cdn.", "unpkg", "jsdelivr"]:
        S.check(f"dashboard.no_external.{needle}", needle not in text, f"found {needle}")


def section_latency(S, c):
    A.must_reset(S, c, A.fleet(deployments=3))
    r, el, err = c.get("/dashboard", key=None)
    S.check("dashboard.latency", el <= 1.0, f"{el:.3f}s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="/workspace/dark-factory-work/exposure-submission/stage-2")
    ap.add_argument("--output", default=None)
    args = ap.parse_args()
    S = Suite()
    image = container = None
    try:
        image = dd.build_image(str(pathlib.Path(args.repo)))
        container, base_url, _ = dd.start_service(image, mode=dd.HOST)
        dd.wait_healthy(base_url, timeout=60.0, container=container)
        c = Client(base_url)
        try:
            for fn in (section_validation, section_versions, section_same, section_yanks,
                       section_freezes, section_slots, section_import, section_dashboard, section_latency):
                S.note("=== " + fn.__name__ + " ===")
                fn(S, c)
        finally:
            c.close()
    except Exception as exc:  # noqa: BLE001
        S.check("audit.crash", False, f"{type(exc).__name__}: {exc}")
    finally:
        if container:
            dd.stop(container)
        if image:
            dd.remove_image(image)
    out = "\n".join(S.lines) + f"\n\n{S.passed}/{S.passed + S.failed} checks passed; {S.failed} failed\n"
    if S.failures:
        out += "\nFAILURES:\n" + "".join(f"- {n}: {d}\n" for n, d in S.failures)
    if args.output:
        pathlib.Path(args.output).write_text(out)
    print(out)
    return 0 if S.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
