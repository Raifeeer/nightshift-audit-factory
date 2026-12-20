#!/usr/bin/env python3
"""Independent stage-3 Exposure conformance audit (new clauses of stage-3.md).

Checks: requires validation and echo, via (spec example, chain, cycle, standalone),
as_of on /exposures, /summary and /deployments/{id} (consistency with the live view at the
same day, boundaries, invalid values), stage-2 export import with the as_of floor, plan rule 3
and rule 4 on the spec's worked example (checked with a generic rule-3 validator), and
latency under concurrent load.

Usage:
  python audit_stage3.py --repo <stage-3 dir> [--stage2 <stage-2 dir>] [--output file]
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, "/workspace/dark-factory-work/harness")
import audit_checks as A  # noqa: E402
from audit_checks import Client, Suite, key, FEED, SCANNER, OPS  # noqa: E402
from harness import docker_driver as dd  # noqa: E402

REL = {}  # (package, version) -> [(package, intro, fixed)] for the rule-3 validator


def v(text):
    return tuple(int(x) for x in text.split("."))


def rel(c, pkg, ver, day=0, requires=None, expect=201, S=None, name=None):
    body = {"package": pkg, "version": ver, "day": day}
    if requires is not None:
        body["requires"] = requires
    r, el, err = c.post("/releases", token=FEED, body=body, key=key())
    if S is not None and name is not None:
        S.check(name, r is not None and r.status_code == expect,
                f"expected {expect}, got {r and r.status_code} {r and r.text[:200]}")
    REL[(pkg, ver)] = [(q["package"], v(q["range"]["introduced"]) if q["range"]["introduced"] else None,
                        v(q["range"]["fixed"]) if q["range"]["fixed"] else None)
                       for q in (requires or [])]
    return r


def req(pkg, intro, fixed):
    return {"package": pkg, "range": {"introduced": intro, "fixed": fixed}}


def in_range(ver, intro, fixed):
    tv = v(ver)
    return (intro is None or tv >= intro) and (fixed is None or tv < fixed)


def section_requires(S, c):
    A.must_reset(S, c, A.fleet(deployments=2))
    bad = {
        "not_list": "libz",
        "eleven": [req(f"p{i}", None, None) for i in range(11)],
        "self_name": [req("app", None, "2.0.0")],
        "duplicate": [req("libz", None, "2.0.0"), req("libz", "1.0.0", None)],
        "intro_ge_fixed": [req("libz", "2.0.0", "1.0.0")],
        "intro_eq_fixed": [req("libz", "1.0.0", "1.0.0")],
        "extra_key": [{"package": "libz", "range": {"introduced": None, "fixed": None}, "x": 1}],
        "missing_range": [{"package": "libz"}],
        "bad_bound_version": [req("libz", None, "2.0")],
        "bad_package": [req("", None, "2.0.0")],
    }
    for name, value in bad.items():
        r, el, err = c.post("/releases", token=FEED, key=key(),
                            body={"package": "app", "version": "1.0.0", "day": 0,
                                  "requires": value})
        S.err(f"requires.bad.{name}_422", r, el, err, 422, "validation_failed")
    # Ten requirements is the most allowed.
    ten = [req(f"p{i}", None, None) for i in range(10)]
    r = rel(c, "app", "1.0.0", 0, ten, S=S, name="requires.ten_accepted_201")
    # Record shows requires as sent; a release without requires shows [].
    r2, el, err = c.post("/releases", token=FEED, key=key(),
                         body={"package": "plainlib", "version": "1.0.0", "day": 0})
    body = S.ok_json("requires.none_record", r2, el, err, 201)
    if body is not None:
        S.check("requires.none_shows_empty_list",
                body.get("release", {}).get("requires") == [], f"got {body}")
    # A requirement on a package with no release yet is accepted.
    rel(c, "app", "1.1.0", 1, [req("never-released", None, None)], S=S,
        name="requires.unreleased_target_201")


def section_via(S, c):
    # Spec example: libz is reached from api and worker, both top-level.
    A.must_reset(S, c, A.fleet(deployments=1))
    rel(c, "libz", "1.0.0")
    rel(c, "libz", "1.1.0")
    rel(c, "libz", "2.0.0")
    rel(c, "api", "1.0.0", requires=[req("libz", None, "1.1.0")])
    rel(c, "worker", "1.0.0", requires=[req("libz", None, "1.1.0")])
    A.advise(c, "V1", "libz", ranges=[{"introduced": None, "fixed": "1.1.0"}])
    A.scan(c, "d1", [{"package": "libz", "version": "1.0.0"},
                     {"package": "api", "version": "1.0.0"},
                     {"package": "worker", "version": "1.0.0"}], day=0)
    r, el, err = c.get("/exposures", token=OPS)
    rows = S.ok_json("via.spec_example_listed", r, el, err) or {}
    rows = rows.get("exposures", [])
    S.check("via.spec_example.libz",
            len(rows) == 1 and sorted(rows[0].get("via", [])) == ["api", "worker"],
            f"via for libz: {rows}")

    # Chain: app -> mid -> core, only app is top-level.
    A.must_reset(S, c, A.fleet(deployments=1))
    rel(c, "app", "1.0.0", requires=[req("mid", None, None)])
    rel(c, "mid", "1.0.0", requires=[req("core", None, None)])
    rel(c, "core", "1.0.0")
    A.advise(c, "V2", "core", ranges=[{"introduced": None, "fixed": "2.0.0"}])
    A.scan(c, "d1", [{"package": "app", "version": "1.0.0"},
                     {"package": "mid", "version": "1.0.0"},
                     {"package": "core", "version": "1.0.0"}], day=0)
    r, el, err = c.get("/exposures", token=OPS)
    rows = (S.ok_json("via.chain_listed", r, el, err) or {}).get("exposures", [])
    S.check("via.chain.core_via_app", len(rows) == 1 and rows[0].get("via") == ["app"],
            f"chain core via: {rows}")

    # Cycle: a <-> b, neither top-level, so via is empty.
    A.must_reset(S, c, A.fleet(deployments=1))
    rel(c, "ca", "1.0.0", requires=[req("cb", None, None)])
    rel(c, "cb", "1.0.0", requires=[req("ca", None, None)])
    A.advise(c, "V3", "cb", ranges=[{"introduced": None, "fixed": "2.0.0"}])
    A.scan(c, "d1", [{"package": "ca", "version": "1.0.0"},
                     {"package": "cb", "version": "1.0.0"}], day=0)
    r, el, err = c.get("/exposures", token=OPS)
    rows = (S.ok_json("via.cycle_listed", r, el, err) or {}).get("exposures", [])
    S.check("via.cycle.empty", len(rows) == 1 and rows[0].get("via") == [],
            f"cycle via: {rows}")

    # Standalone: a top-level package reaches itself.
    A.must_reset(S, c, A.fleet(deployments=1))
    rel(c, "solo", "1.0.0")
    A.advise(c, "V4", "solo", ranges=[{"introduced": None, "fixed": "2.0.0"}])
    A.scan(c, "d1", [{"package": "solo", "version": "1.0.0"}], day=0)
    r, el, err = c.get("/exposures", token=OPS)
    rows = (S.ok_json("via.self_listed", r, el, err) or {}).get("exposures", [])
    S.check("via.self_top_level", len(rows) == 1 and rows[0].get("via") == ["solo"],
            f"standalone via: {rows}")


def section_as_of(S, c):
    """Timeline: release+advisory+scan day 0; exploited day 1; scan upgrade day 2; a later
    release on day 40 so the clock passes fix_by. Live view at day 1 must equal as_of=1."""
    A.must_reset(S, c, A.fleet(deployments=2))
    rel(c, "libz", "1.0.0")
    rel(c, "libz", "2.0.0")
    A.advise(c, "T1", "libz", ranges=[{"introduced": None, "fixed": "2.0.0"}],
             severity=75, day=0)
    A.scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0)
    A.flag(c, "T1", day=1)
    r, el, err = c.get("/exposures", token=OPS)
    live1 = S.ok_json("as_of.live_day1", r, el, err)
    r, el, err = c.get("/summary", token=OPS)
    sum1 = S.ok_json("as_of.summary_live_day1", r, el, err)
    A.scan(c, "d1", [{"package": "libz", "version": "2.0.0"}], day=2)
    r, el, err = c.get("/exposures", token=OPS, params={"as_of": 1})
    past = S.ok_json("as_of.exposures_1", r, el, err)
    if live1 is not None and past is not None:
        S.check("as_of.exposures_match_live_at_day", past == live1,
                f"live {live1} vs as_of {past}")
    r, el, err = c.get("/summary", token=OPS, params={"as_of": 1})
    sp = S.ok_json("as_of.summary_1", r, el, err)
    if sum1 is not None and sp is not None:
        S.check("as_of.summary_match_live_at_day", sp == sum1,
                f"live {sum1} vs as_of {sp}")
    if sp is not None:
        S.check("as_of.summary_day_field", sp.get("day") == 1, f"{sp}")
    # Before the exposure opened.
    r, el, err = c.get("/exposures", token=OPS, params={"as_of": 0})
    p0 = S.ok_json("as_of.exposures_0", r, el, err)
    if p0 is not None:
        rows = p0.get("exposures", [])
        S.check("as_of.exploited_false_before_flag",
                len(rows) == 1 and rows[0]["exploited"] is False and rows[0]["version"] == "1.0.0",
                f"{rows}")
    # After the upgrade on day 2, nothing is open at day 2.
    r, el, err = c.get("/exposures", token=OPS, params={"as_of": 2})
    p2 = S.ok_json("as_of.exposures_2", r, el, err)
    if p2 is not None:
        S.check("as_of.closed_after_upgrade", p2.get("exposures") == [], f"{p2}")
    # Overdue boundary: fix_by = opened(0) + band(75). Move the clock past it.
    A.release(c, "unrelated", "1.0.0", day=40, k=key())
    r, el, err = c.get("/exposures", token=OPS, params={"as_of": 1})
    cur = S.ok_json("as_of.exposures_for_fix_by", r, el, err)
    if cur is not None and cur.get("exposures"):
        fix_by = cur["exposures"][0]["fix_by"]
        r, el, err = c.get("/exposures", token=OPS, params={"as_of": fix_by})
        at = S.ok_json("as_of.at_fix_by", r, el, err)
        if at is not None and at.get("exposures"):
            S.check("as_of.not_overdue_at_fix_by", at["exposures"][0]["overdue"] is False,
                    f"fix_by {fix_by}: {at['exposures'][0]}")
        r, el, err = c.get("/exposures", token=OPS, params={"as_of": fix_by + 1})
        # The exposure closed at day 2, so use the open-at-day-1 view: overdue must flip
        # only when the exposure is still open, which it is not after day 1.
        # Check the boundary on a deployment kept open instead (below).
    # Overdue boundary with an exposure that stays open.
    A.must_reset(S, c, A.fleet(deployments=1))
    rel(c, "libz", "1.0.0")
    A.advise(c, "T2", "libz", ranges=[{"introduced": None, "fixed": "2.0.0"}],
             severity=75, day=0)
    A.scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0)
    A.release(c, "unrelated", "1.0.0", day=40, k=key())
    r, el, err = c.get("/exposures", token=OPS)
    cur = S.ok_json("as_of.open_now", r, el, err)
    if cur is not None and cur.get("exposures"):
        fix_by = cur["exposures"][0]["fix_by"]
        r, el, err = c.get("/exposures", token=OPS, params={"as_of": fix_by})
        at = S.ok_json("as_of.open_at_fix_by", r, el, err)
        if at is not None and at.get("exposures"):
            S.check("as_of.overdue_boundary_at_fix_by", at["exposures"][0]["overdue"] is False,
                    f"{at}")
        r, el, err = c.get("/exposures", token=OPS, params={"as_of": fix_by + 1})
        at2 = S.ok_json("as_of.open_after_fix_by", r, el, err)
        if at2 is not None and at2.get("exposures"):
            S.check("as_of.overdue_after_fix_by", at2["exposures"][0]["overdue"] is True,
                    f"{at2}")
        else:
            S.check("as_of.overdue_after_fix_by", False, f"no exposure at {fix_by + 1}: {at2}")
    # Invalid as_of values: each is 422 validation_failed.
    for name, raw in [("neg", "-1"), ("text", "abc"), ("float", "1.0"), ("empty", ""),
                      ("future", "41"), ("leading_plus", "+1"), ("huge", "9999999999")]:
        r, el, err = c.get("/exposures", token=OPS, params={"as_of": raw})
        S.err(f"as_of.invalid.exposures.{name}_422", r, el, err, 422, "validation_failed")
        r, el, err = c.get("/summary", token=OPS, params={"as_of": raw})
        S.err(f"as_of.invalid.summary.{name}_422", r, el, err, 422, "validation_failed")
    r, el, err = c.get("/exposures", token=OPS, params={"as_of": "40"})
    S.req("as_of.accepted_last_day", r, el, err, 200)

    # Deployment as_of: criticality and windows change on day 3, first scan on day 2.
    A.must_reset(S, c, A.fleet(deployments=1))
    rel(c, "libz", "1.0.0")
    A.change(c, "d1", {"day": 1, "criticality": 4})
    A.scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=2)
    A.change(c, "d1", {"day": 3, "criticality": 5, "windows": [2, 5]})
    r, el, err = c.get("/deployments/d1", token=OPS, params={"as_of": 1})
    d1 = S.ok_json("as_of.dep_1", r, el, err)
    if d1 is not None:
        dep = d1.get("deployment", {})
        S.check("as_of.dep_day1_settings_and_no_scan",
                dep.get("criticality") == 4 and dep.get("windows") == [0] and
                dep.get("last_scan_day") is None and dep.get("packages") == [],
                f"{dep}")
    r, el, err = c.get("/deployments/d1", token=OPS, params={"as_of": 2})
    d2 = S.ok_json("as_of.dep_2", r, el, err)
    if d2 is not None:
        dep = d2.get("deployment", {})
        S.check("as_of.dep_day2_scan", dep.get("last_scan_day") == 2 and
                dep.get("criticality") == 4 and
                dep.get("packages") == [{"ecosystem": "plain", "package": "libz",
                                         "version": "1.0.0"}], f"{dep}")
    r, el, err = c.get("/deployments/d1", token=OPS)
    now = S.ok_json("as_of.dep_now", r, el, err)
    if now is not None:
        S.check("as_of.dep_now_criticality", now["deployment"].get("criticality") == 5,
                f"{now}")
    r, el, err = c.get("/deployments/d1", token=OPS, params={"as_of": 99})
    S.err("as_of.dep_future_422", r, el, err, 422, "validation_failed")

    # Validation order: as_of is checked after limit and after.
    r, el, err = c.get("/exposures", token=OPS, params={"as_of": "abc", "limit": "0"})
    S.err("as_of.order_limit_first", r, el, err, 422, "validation_failed")


def section_plan_example(S, c):
    """Spec worked example (stage-3.md Plans). d1 is in its window on day 0, runs libz, api
    and worker at 1.0.0. Expect slots=3 to close libz, slots=2 to stay within rule 3."""
    for slots in (3, 2):
        A.must_reset(S, c, A.fleet(deployments=1))
        REL.clear()
        rel(c, "libz", "1.0.0")
        rel(c, "libz", "1.1.0")
        rel(c, "libz", "2.0.0")
        rel(c, "api", "1.0.0", requires=[req("libz", None, "1.1.0")])
        rel(c, "api", "2.0.0", requires=[req("libz", "1.1.0", None)])
        rel(c, "worker", "1.0.0", requires=[req("libz", None, "1.1.0")])
        rel(c, "worker", "2.0.0", requires=[req("libz", "1.1.0", "2.0.0")])
        A.advise(c, "P1", "libz", ranges=[{"introduced": None, "fixed": "1.1.0"}])
        before = {"libz": "1.0.0", "api": "1.0.0", "worker": "1.0.0"}
        A.scan(c, "d1", [{"package": p, "version": ver} for p, ver in before.items()], day=0)
        r, el, err = A.plan(c, day=0, slots=slots)
        body = S.ok_json(f"plan.example.slots{slots}_201", r, el, err, 201)
        if body is None:
            continue
        ups = body.get("plan", {}).get("upgrades", [])
        S.check(f"plan.example.slots{slots}_within_slots", len(ups) <= slots,
                f"{len(ups)} upgrades with slots={slots}")
        after = dict(before)
        for u in ups:
            after[u["package"]] = u["version"]
        broken = rule3_violations("d1", before, after, [(u["package"], u["version"]) for u in ups])
        S.check(f"plan.example.slots{slots}_rule3", not broken, "; ".join(broken))
        if slots == 3:
            S.check("plan.example.slots3_closes_libz", v(after["libz"]) >= (1, 1, 0),
                    f"libz after plan: {after['libz']}; upgrades {ups}")
            S.check("plan.example.slots3_three_upgrades",
                    sorted((u["package"], u["version"]) for u in ups) ==
                    [("api", "2.0.0"), ("libz", "1.1.0"), ("worker", "2.0.0")],
                    f"got {ups}")


def rule3_violations(d_id, before, after, ups):
    """Rule 3 of stage-3.md: after the upgrades, every requirement of an upgraded package
    holds, and so does every requirement on an upgraded package."""
    bad = []
    upgraded = {p for p, _ in ups}
    for pkg, ver in after.items():
        for tgt, intro, fixed in REL.get((pkg, ver), []):
            if pkg not in upgraded and tgt not in upgraded:
                continue
            got = after.get(tgt)
            if got is None or not in_range(got, intro, fixed):
                bad.append(f"{pkg} {ver} requires {tgt} in [{intro},{fixed}) but runs {got}")
    return bad


def section_import_stage2(S, c, stage2_image):
    """Stage-2 export imported into stage 3: floor, idempotent replay, ecosystems kept."""
    container2, base2, _ = dd.start_service(stage2_image, mode=dd.HOST)
    try:
        dd.wait_healthy(base2, timeout=60.0, container=container2)
        c2 = Client(base2)
        try:
            c2.post("/_test/reset", token=None, body=A.fleet(deployments=2), key=None)
            k1 = key()
            body1 = {"package": "libz", "version": "1.0.0", "day": 0}
            r1, _, _ = c2.post("/releases", token=FEED, key=k1, body=body1)
            c2.post("/releases", token=FEED, key=key(), body={
                "ecosystem": "wren", "package": "app", "version": "1.0.0", "day": 0})
            c2.post("/advisories", token=FEED, key=key(), body={
                "advisory_id": "W1", "ecosystem": "wren", "package": "app",
                "ranges": [{"introduced": None, "fixed": "2.0.0"}],
                "severity": 50, "likelihood": 50, "day": 0})
            c2.post("/deployments/d1/scans", token=SCANNER, key=key(), body={
                "day": 0, "packages": [{"ecosystem": "wren", "package": "app", "version": "1.0.0"}]})
            # Advance accepted_day so the floor is measurable.
            c2.post("/releases", token=FEED, key=key(),
                    body={"package": "libz", "version": "3.0.0", "day": 5})
            r, _, _ = c2.get("/_test/export")
            doc = r.json() if r is not None and r.status_code == 200 else None
        finally:
            c2.close()
    finally:
        dd.stop(container2)
    if doc is None:
        S.check("import2.export", False, "stage-2 export failed")
        return
    A.must_reset(S, c, A.fleet(deployments=2))
    r, el, err = c.post("/_test/import", body=doc, key=None, timeout=10.0)
    S.check("import2.stage2_export_204", r is not None and r.status_code == 204,
            f"{r and r.status_code} {r and r.text[:200]}")
    # Idempotent replay of a response completed before the export.
    r, el, err = c.post("/releases", token=FEED, key=k1, body=body1)
    S.check("import2.replay_same_response",
            r is not None and r.status_code == 201 and r1 is not None and r.json() == r1.json(),
            f"replay {r and r.status_code} {r and r.text[:200]} vs {r1 and r1.text[:200]}")
    # Releases from stage 2 require nothing.
    rr, el, err = c.post("/releases", token=FEED, key=key(),
                         body={"package": "libz", "version": "4.0.0", "day": 6})
    S.check("import2.new_release_requires_empty",
            rr is not None and rr.json().get("release", {}).get("requires") == [],
            f"{rr and rr.text[:200]}")
    # Floor is the stage-2 accepted day (5): earlier as_of is 422, 5 is accepted.
    r, el, err = c.get("/exposures", token=OPS, params={"as_of": 4})
    S.err("import2.floor_below_422", r, el, err, 422, "validation_failed")
    r, el, err = c.get("/summary", token=OPS, params={"as_of": 4})
    S.err("import2.summary_floor_below_422", r, el, err, 422, "validation_failed")
    r, el, err = c.get("/exposures", token=OPS, params={"as_of": 5})
    S.req("import2.floor_at_200", r, el, err, 200)
    # Wren ecosystem kept through the import.
    r, el, err = c.get("/exposures", token=OPS, params={"ecosystem": "wren"})
    rows = (S.ok_json("import2.wren_filter", r, el, err) or {}).get("exposures", [])
    S.check("import2.wren_kept", len(rows) == 1 and rows[0]["ecosystem"] == "wren",
            f"wren rows {rows}")


def section_latency(S, c):
    """Concurrent GET /exposures?as_of, /summary and POST /plans on a larger fleet. Every
    request must finish in under 1 s."""
    A.must_reset(S, c, A.fleet(deployments=60))
    for i in range(20):
        rel(c, f"lib{i}", "1.0.0")
        rel(c, f"lib{i}", "2.0.0")
        A.advise(c, f"L{i}", f"lib{i}", ranges=[{"introduced": None, "fixed": "2.0.0"}],
                 severity=50 + i, day=0)
    for d in range(60):
        A.scan(c, f"d{d + 1}", [{"package": f"lib{i}", "version": "1.0.0"} for i in range(20)],
               day=0)
    A.release(c, "unrelated", "1.0.0", day=7, k=key())
    worst = [0.0]
    errors = []

    def hit(i):
        cc = Client(c.base_url, timeout=5.0)
        try:
            out = []
            for _ in range(5):
                path = "/exposures" if i % 2 == 0 else "/summary"
                r, el, err = cc.get(path, token=OPS, params={"as_of": (i % 3)})
                out.append((el, r.status_code if r is not None else None, err))
            return out
        finally:
            cc.close()

    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(hit, i) for i in range(8)]
        r, el, err = A.plan(c, day=7, slots=10)
        plan_ms = el
        for f in cf.as_completed(futs):
            for el2, status, e in f.result():
                worst[0] = max(worst[0], el2)
                if status != 200:
                    errors.append((status, e))
    S.check("latency.concurrent_reads_under_1s", worst[0] < 1.0, f"slowest {worst[0]:.3f}s")
    S.check("latency.concurrent_reads_200", not errors, f"{errors[:5]}")
    S.check("latency.plan_under_1s", plan_ms < 1.0, f"plan took {plan_ms:.3f}s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="/workspace/dark-factory-work/exposure-submission/stage-3")
    ap.add_argument("--stage2", default="/workspace/dark-factory-work/exposure-submission/stage-2")
    ap.add_argument("--output", default=None)
    args = ap.parse_args()
    S = Suite()
    image = container = stage2_image = None
    try:
        image = dd.build_image(str(pathlib.Path(args.repo)))
        stage2_image = dd.build_image(str(pathlib.Path(args.stage2)))
        container, base_url, _ = dd.start_service(image, mode=dd.HOST)
        dd.wait_healthy(base_url, timeout=60.0, container=container)
        c = Client(base_url)
        try:
            for fn in (section_requires, section_via, section_as_of, section_plan_example,
                       lambda S_, c_: section_import_stage2(S_, c_, stage2_image),
                       section_latency):
                name = getattr(fn, "__name__", "import_stage2")
                S.note("=== " + name + " ===")
                fn(S, c)
        finally:
            c.close()
    except Exception as exc:  # noqa: BLE001
        S.check("audit.crash", False, f"{type(exc).__name__}: {exc}")
    finally:
        if container:
            dd.stop(container)
        if stage2_image:
            dd.remove_image(stage2_image)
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
