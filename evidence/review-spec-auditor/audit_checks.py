#!/usr/bin/env python3
"""Independent stage-1 Exposure conformance audit.

Builds a clean Docker image from a stage-1 folder, starts it under the spec's resource
limits, and checks clauses the shipped smoke suite does not cover. Also tests SIGKILL
restart persistence using the same container.

Usage:
  python audit_checks.py --repo <stage-1 dir> [--keep] [--skip-restart]
"""
from __future__ import annotations

import argparse
import concurrent.futures
import copy
import json
import pathlib
import subprocess
import sys
import time
import uuid

sys.path.insert(0, "/workspace/dark-factory-work/harness")
import httpx  # noqa: E402
from harness import docker_driver as dd  # noqa: E402

FEED = "feed-token"
SCANNER = "scanner-token"
OPS = "ops-token"
T1 = "team-token-t1"
T2 = "team-token-t2"
MISSING = object()
PUB = "public-token"


def key():
    return uuid.uuid4().hex


def fleet(deployments=3, teams=2):
    team_ids = [f"t{i + 1}" for i in range(teams)]
    windows = ([0], [0, 3], [0, 1, 2, 3, 4, 5, 6])
    crit = (3, 5, 1)
    return {
        "teams": [{"team_id": t, "token": f"team-token-{t}"} for t in team_ids],
        "deployments": [
            {"deployment_id": f"d{i + 1}", "team_id": team_ids[i % teams],
             "criticality": crit[i % 3], "windows": list(windows[i % 3])}
            for i in range(deployments)
        ],
        "feed_token": FEED, "scanner_token": SCANNER, "ops_token": OPS,
    }


class Client:
    def __init__(self, base_url, timeout=1.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.http = httpx.Client(base_url=self.base_url, timeout=timeout)

    def close(self):
        self.http.close()

    def request(self, method, path, *, token=None, body=MISSING, key=MISSING,
                content=None, timeout=None, headers=None, params=None):
        hdrs = dict(headers or {})
        if token is not None:
            hdrs["Authorization"] = f"Bearer {token}"
        if key is not MISSING and key is not None:
            hdrs["Idempotency-Key"] = key
        if body is not MISSING or content is not None:
            hdrs.setdefault("Content-Type", "application/json")
        kwargs = {"headers": hdrs}
        if body is not MISSING:
            kwargs["json"] = body
        if content is not None:
            kwargs["content"] = content
        if timeout is not None:
            kwargs["timeout"] = timeout
        if params is not None:
            kwargs["params"] = params
        start = time.perf_counter()
        try:
            r = self.http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            return None, time.perf_counter() - start, f"{type(exc).__name__}: {exc}"
        return r, time.perf_counter() - start, ""

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, **kw):
        return self.request("POST", path, **kw)


class Suite:
    def __init__(self):
        self.passed = 0
        self.failed = 0
        self.failures = []
        self.lines = []

    def check(self, name, ok, detail=""):
        if ok:
            self.passed += 1
            self.lines.append(f"PASS {name}")
        else:
            self.failed += 1
            self.failures.append((name, detail))
            self.lines.append(f"FAIL {name} -- {detail}")

    def note(self, text):
        self.lines.append(f"NOTE {text}")

    def req(self, name, r, elapsed, err, status=None, max_time=None):
        """Basic transport/status/static check for one request."""
        if r is None:
            self.check(name + ".transport", False, f"request failed: {err} ({elapsed:.3f}s)")
            return False
        ok = status is None or r.status_code == status
        self.check(name, ok, f"expected {status}, got {r.status_code} {r.text[:300]!r}")
        if max_time is not None:
            self.check(name + ".latency", elapsed <= max_time,
                       f"{elapsed:.3f}s > {max_time}s")
        return ok

    def err(self, name, r, elapsed, err, status, code):
        if r is None:
            self.check(name, False, f"transport error: {err}")
            return
        body = None
        try:
            body = r.json()
        except ValueError:
            pass
        got_code = None
        msg_ok = False
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            got_code = body["error"].get("code")
            msg_ok = isinstance(body["error"].get("message"), str)
        ok = r.status_code == status and got_code == code and msg_ok
        self.check(name, ok,
                   f"expected {status} {code} with error envelope, got {r.status_code} "
                   f"{r.text[:300]!r}")

    def ok_json(self, name, r, elapsed, err, status=200):
        if r is None:
            self.check(name, False, f"transport error: {err}")
            return None
        if r.status_code != status:
            self.check(name, False, f"expected {status}, got {r.status_code} {r.text[:300]!r}")
            return None
        try:
            return r.json()
        except ValueError:
            self.check(name, False, f"response not JSON: {r.text[:300]!r}")
            return None


def reset(c, body=None, expect=204):
    r, el, err = c.post("/_test/reset", body=body if body is not None else fleet(),
                        key=None, timeout=10.0)
    return r, el, err


def must_reset(S, c, body=None):
    r, el, err = reset(c, body)
    if r is None:
        S.check("setup.reset", False, f"transport: {err}")
        raise SystemExit("service unreachable")
    S.check("setup.reset", r.status_code == 204 and r.content == b"",
            f"expected 204 empty, got {r.status_code} {r.content[:200]!r}")
    return r


def release(c, package, version, day=0, token=FEED, k=MISSING, timeout=None):
    return c.post("/releases", token=token,
                  body={"package": package, "version": version, "day": day},
                  key=key() if k is MISSING else k, timeout=timeout)


def advise(c, aid="A1", package="libz", ranges=None, severity=75, likelihood=100,
           day=0, token=FEED, k=MISSING, extra=None):
    body = {"advisory_id": aid, "package": package,
            "ranges": ranges if ranges is not None
            else [{"introduced": "1.0.0", "fixed": "1.2.0"}],
            "severity": severity, "likelihood": likelihood, "day": day}
    if extra:
        body.update(extra)
    return c.post("/advisories", token=token, body=body,
                  key=key() if k is MISSING else k)


def flag(c, aid="A1", day=0, token=FEED, k=MISSING):
    return c.post(f"/advisories/{aid}/exploited", token=token, body={"day": day},
                  key=key() if k is MISSING else k)


def scan(c, did="d1", packages=None, day=0, token=SCANNER, k=MISSING):
    body = {"day": day, "packages": packages if packages is not None
            else [{"package": "libz", "version": "1.0.0"}]}
    return c.post(f"/deployments/{did}/scans", token=token, body=body,
                  key=key() if k is MISSING else k)


def plan(c, day=0, slots=10, token=OPS, k=MISSING):
    return c.post("/plans", token=token, body={"day": day, "slots": slots},
                  key=key() if k is MISSING else k)


def new_token(c, body, token=OPS, k=MISSING):
    return c.post("/tokens", token=token, body=body,
                  key=key() if k is MISSING else k)


def change(c, did="d1", body=None, token=OPS, k=MISSING):
    return c.post(f"/deployments/{did}/changes", token=token, body=body,
                  key=key() if k is MISSING else k)


# ---------------------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------------------

def section_reset(S, c):
    must_reset(S, c)
    r, el, err = c.get("/health")
    S.req("reset.health_200", r, el, err, 200)
    S.check("reset.health_latency", el <= 1.0, f"{el:.3f}s")

    r, el, err = c.get("/health", token="garbage")
    S.req("reset.health_with_bad_token_200", r, el, err, 200)

    # malformed / wrong-shape bodies
    for name, kwargs in [
        ("malformed_json", {"content": b"{"}),
        ("array_body", {"body": []}),
        ("string_body", {"body": "x"}),
        ("missing_teams", {"body": {k: v for k, v in fleet().items() if k != "teams"}}),
        ("missing_feed", {"body": {k: v for k, v in fleet().items() if k != "feed_token"}}),
        ("extra_field", {"body": {**fleet(), "extra": 1}}),
    ]:
        r, el, err = c.post("/_test/reset", key=None, timeout=10.0, **kwargs)
        S.err("reset.invalid." + name, r, el, err, 422, "validation_failed")

    base = fleet()
    dup_team = copy.deepcopy(base)
    dup_team["teams"].append({"team_id": "t1", "token": "other-token"})
    dup_dep = copy.deepcopy(base)
    dup_dep["deployments"].append({"deployment_id": "d1", "team_id": "t2",
                                   "criticality": 1, "windows": [0]})
    dup_tok_team = copy.deepcopy(base)
    dup_tok_team["teams"][1]["token"] = dup_tok_team["teams"][0]["token"]
    dup_tok_role = copy.deepcopy(base)
    dup_tok_role["teams"][0]["token"] = dup_tok_role["feed_token"]
    bad_team_ref = copy.deepcopy(base)
    bad_team_ref["deployments"][0]["team_id"] = "zz"
    bad_team_id = copy.deepcopy(base)
    bad_team_id["teams"][0]["team_id"] = "bad id"
    bad_dep_id = copy.deepcopy(base)
    bad_dep_id["deployments"][0]["deployment_id"] = "bad/id"
    empty_team_id = copy.deepcopy(base)
    empty_team_id["teams"][0]["team_id"] = ""
    empty_token = copy.deepcopy(base)
    empty_token["teams"][0]["token"] = ""
    nonstr_token = copy.deepcopy(base)
    nonstr_token["feed_token"] = 5
    for name, b in [
        ("dup_team_id", dup_team), ("dup_dep_id", dup_dep),
        ("dup_token_teams", dup_tok_team), ("dup_token_role", dup_tok_role),
        ("unknown_team_ref", bad_team_ref), ("bad_team_id", bad_team_id),
        ("bad_dep_id", bad_dep_id), ("empty_team_id", empty_team_id),
        ("empty_token", empty_token), ("nonstring_token", nonstr_token),
    ]:
        r, el, err = reset(c, b)
        S.err("reset.invalid." + name, r, el, err, 422, "validation_failed")

    for field, values in [
        ("criticality", [0, 6, True, "3", 1.5, None]),
        ("windows", [[], [7], [-1], [0, 0], [True], "0", [0, 7]]),
    ]:
        for idx, val in enumerate(values):
            b = fleet()
            b["deployments"][0][field] = val
            r, el, err = reset(c, b)
            S.err(f"reset.invalid.{field}.{idx}", r, el, err, 422, "validation_failed")

    # invalid reset changes nothing
    must_reset(S, c)
    r, el, err = release(c, "libz", "1.0.0", day=5)
    S.req("reset.before_invalid.release", r, el, err, 201)
    bad = fleet()
    bad["teams"][0]["token"] = ""
    r, el, err = reset(c, bad)
    S.err("reset.invalid.after_valid", r, el, err, 422, "validation_failed")
    r, el, err = c.get("/summary", token=OPS)
    body = S.ok_json("reset.invalid_keeps_state", r, el, err)
    S.check("reset.invalid_keeps_state.day5", isinstance(body, dict) and body.get("day") == 5,
            f"got {body}")
    r, el, err = c.get("/deployments/d1", token=T1)
    S.req("reset.invalid_keeps_tokens", r, el, err, 200)


def section_auth(S, c):
    must_reset(S, c)
    # Setup a release, advisory, scan so reads work.
    release(c, "libz", "1.0.0", day=0)
    advise(c, "A1", severity=75, day=0)
    scan(c, "d1", day=0)

    endpoints = [
        ("GET", "/deployments/d1", MISSING),
        ("GET", "/exposures", MISSING),
        ("GET", "/summary", MISSING),
        ("GET", "/advisories/A1", MISSING),
        ("POST", "/releases", {"package": "libq", "version": "1.0.0", "day": 0}),
        ("POST", "/advisories", {"advisory_id": "A2", "package": "libq",
                                 "ranges": [{"introduced": None, "fixed": "2.0.0"}],
                                 "severity": 10, "likelihood": 10, "day": 0}),
        ("POST", "/advisories/A1/exploited", {"day": 0}),
        ("POST", "/deployments/d1/scans", {"day": 0, "packages": []}),
        ("POST", "/deployments/d1/changes", {"day": 0, "criticality": 2}),
        ("POST", "/tokens", {"team_id": "t1", "token": "x", "day": 0}),
        ("POST", "/plans", {"day": 0, "slots": 1}),
    ]
    for i, (method, path, body) in enumerate(endpoints):
        kw = {"token": None}
        if method == "POST":
            kw["body"] = body
            kw["key"] = key()
        r, el, err = c.request(method, path, **kw)
        S.err(f"auth.missing_{i}_{method}_{path}", r, el, err, 401, "unauthenticated")
        kw["token"] = "no-such-token"
        r, el, err = c.request(method, path, **kw)
        S.err(f"auth.unknown_{i}_{method}_{path}", r, el, err, 401, "unauthenticated")

    def forbidden(name, method, path, token, body=MISSING):
        kw = {"token": token}
        if method == "POST":
            kw["body"] = body if body is not MISSING else {}
            kw["key"] = key()
        r, el, err = c.request(method, path, **kw)
        S.err(name, r, el, err, 403, "forbidden")

    forbidden("auth.feed_get_deployment", "GET", "/deployments/d1", FEED)
    forbidden("auth.feed_get_exposures", "GET", "/exposures", FEED)
    forbidden("auth.feed_get_summary", "GET", "/summary", FEED)
    forbidden("auth.feed_get_advisory", "GET", "/advisories/A1", FEED)
    forbidden("auth.feed_scan", "POST", "/deployments/d1/scans", FEED,
              {"day": 0, "packages": []})
    forbidden("auth.feed_change", "POST", "/deployments/d1/changes", FEED,
              {"day": 0, "criticality": 2})
    forbidden("auth.feed_tokens", "POST", "/tokens", FEED,
              {"team_id": "t1", "token": "z", "day": 0})
    forbidden("auth.feed_plan", "POST", "/plans", FEED, {"day": 0, "slots": 1})

    forbidden("auth.scanner_release", "POST", "/releases", SCANNER,
              {"package": "libq", "version": "1.0.0", "day": 0})
    forbidden("auth.scanner_advisory", "POST", "/advisories", SCANNER,
              {"advisory_id": "A2", "package": "libq",
               "ranges": [{"introduced": None, "fixed": "2.0.0"}],
               "severity": 10, "likelihood": 10, "day": 0})
    forbidden("auth.scanner_exploited", "POST", "/advisories/A1/exploited", SCANNER,
              {"day": 0})
    forbidden("auth.scanner_plan", "POST", "/plans", SCANNER, {"day": 0, "slots": 1})
    forbidden("auth.scanner_change", "POST", "/deployments/d1/changes", SCANNER,
              {"day": 0, "criticality": 2})
    forbidden("auth.scanner_tokens", "POST", "/tokens", SCANNER,
              {"team_id": "t1", "token": "z", "day": 0})
    forbidden("auth.scanner_get_deployment", "GET", "/deployments/d1", SCANNER)
    forbidden("auth.scanner_get_exposures", "GET", "/exposures", SCANNER)
    forbidden("auth.scanner_get_summary", "GET", "/summary", SCANNER)
    forbidden("auth.scanner_get_advisory", "GET", "/advisories/A1", SCANNER)

    forbidden("auth.team_release", "POST", "/releases", T1,
              {"package": "libq", "version": "1.0.0", "day": 0})
    forbidden("auth.team_advisory", "POST", "/advisories", T1,
              {"advisory_id": "A2", "package": "libq",
               "ranges": [{"introduced": None, "fixed": "2.0.0"}],
               "severity": 10, "likelihood": 10, "day": 0})
    forbidden("auth.team_scan", "POST", "/deployments/d1/scans", T1,
              {"day": 0, "packages": []})
    forbidden("auth.team_plan", "POST", "/plans", T1, {"day": 0, "slots": 1})
    forbidden("auth.team_change", "POST", "/deployments/d1/changes", T1,
              {"day": 0, "criticality": 2})
    forbidden("auth.team_tokens", "POST", "/tokens", T1,
              {"team_id": "t1", "token": "z", "day": 0})
    forbidden("auth.team_summary", "GET", "/summary", T1)
    forbidden("auth.team_advisory_get", "GET", "/advisories/A1", T1)

    forbidden("auth.ops_release", "POST", "/releases", OPS,
              {"package": "libq", "version": "1.0.0", "day": 0})
    forbidden("auth.ops_advisory", "POST", "/advisories", OPS,
              {"advisory_id": "A2", "package": "libq",
               "ranges": [{"introduced": None, "fixed": "2.0.0"}],
               "severity": 10, "likelihood": 10, "day": 0})
    forbidden("auth.ops_exploited", "POST", "/advisories/A1/exploited", OPS, {"day": 0})
    forbidden("auth.ops_scan", "POST", "/deployments/d1/scans", OPS,
              {"day": 0, "packages": []})

    # allowed reads / own vs other team
    r, el, err = c.get("/deployments/d1", token=T1)
    S.req("auth.team_own_deployment_200", r, el, err, 200)
    r, el, err = c.get("/deployments/d3", token=T1)
    S.req("auth.team_own_other_deployment_200", r, el, err, 200)
    r, el, err = c.get("/deployments/d2", token=T1)
    S.err("auth.team_other_deployment_404", r, el, err, 404, "not_found")
    r, el, err = c.get("/deployments/d1", token=T2)
    S.err("auth.team2_other_deployment_404", r, el, err, 404, "not_found")
    r, el, err = c.get("/deployments/d1", token=OPS)
    S.req("auth.ops_deployment_200", r, el, err, 200)
    r, el, err = c.get("/advisories/A1", token=OPS)
    S.req("auth.ops_advisory_200", r, el, err, 200)
    r, el, err = c.get("/summary", token=OPS)
    S.req("auth.ops_summary_200", r, el, err, 200)
    r, el, err = c.get("/exposures", token=T1)
    body = S.ok_json("auth.team_exposures_200", r, el, err)
    if isinstance(body, dict):
        S.check("auth.team_exposures_only_own",
                all(e.get("deployment_id") in ("d1", "d3") for e in body.get("exposures", [])),
                f"got {body}")
    r, el, err = c.get("/exposures", token=T2)
    body = S.ok_json("auth.team2_exposures_200", r, el, err)
    if isinstance(body, dict):
        S.check("auth.team2_exposures_only_own",
                all(e.get("deployment_id") == "d2" for e in body.get("exposures", [])),
                f"got {body}")


def section_order(S, c):
    must_reset(S, c)
    release(c, "libz", "1.0.0", day=0)
    release(c, "libz", "1.2.0", day=0)
    advise(c, "A1", day=0)

    bad_scan = {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"},
                                       {"package": "libz", "version": "1.0.0"}]}
    # token before permission before path id before body
    r, el, err = c.post("/deployments/nope/scans", token="bogus", body=bad_scan, key=key())
    S.err("order.token_first", r, el, err, 401, "unauthenticated")
    r, el, err = c.post("/deployments/nope/scans", token=FEED, body=bad_scan, key=key())
    S.err("order.permission_second", r, el, err, 403, "forbidden")
    r, el, err = c.post("/deployments/nope/scans", token=SCANNER, body=bad_scan, key=key())
    S.err("order.path_id_third", r, el, err, 404, "not_found")
    r, el, err = c.post("/deployments/d1/scans", token=SCANNER, body=bad_scan, key=key())
    S.err("order.body_fourth", r, el, err, 422, "validation_failed")
    r, el, err = c.get("/deployments/nope", token=FEED)
    S.err("order.permission_before_unknown_id_get", r, el, err, 403, "forbidden")

    # body before repeated key
    k = key()
    r, el, err = scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0, k=k)
    S.req("order.setup_scan", r, el, err, 200)
    r, el, err = scan(c, "d1", bad_scan["packages"], day=0, k=k)
    S.err("order.body_before_repeated_key", r, el, err, 422, "validation_failed")

    # stale_time before state: release a fresh package at day 5, then same at day 4
    k = key()
    r, el, err = release(c, "orderpkg", "1.0.0", day=5, k=k)
    S.req("order.setup_release_day5", r, el, err, 201)
    r, el, err = release(c, "orderpkg", "1.0.0", day=4)
    S.err("order.stale_before_already_released", r, el, err, 409, "stale_time")

    # repeated key before stale_time: replay old body after highest day has advanced
    r, el, err = scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=20)
    S.req("order.advance_day", r, el, err, 200)
    r, el, err = release(c, "orderpkg", "1.0.0", day=5, k=k)
    S.req("order.replay_before_stale", r, el, err, 201)
    S.check("order.replay_before_stale.body",
            r is not None and r.text and r.json().get("release", {}).get("day") == 5,
            f"got {r.text[:200] if r is not None else None}")


def section_names_versions_days(S, c):
    must_reset(S, c)
    # valid versions
    for v in ("0.0.0", "1.2.3", "999999999.999999999.999999999", "1.10.0"):
        r, el, err = release(c, "ok-" + v.replace(".", "-"), v, day=0)
        S.req("ver.valid." + v, r, el, err, 201)
    bad_versions = ["01.2.3", "1.02.3", "1.2.03", "1.2", "1.2.3.4", "1.2.-1",
                    "-1.2.3", "a.b.c", "1.2.3 ", " 1.2.3", "1..3",
                    "1000000000.0.0", "0.1000000000.0", "0.0.1000000000", "",
                    "1.2.3\n", 123, None, True]
    for i, v in enumerate(bad_versions):
        r, el, err = release(c, "badver", v, day=0)
        S.err(f"ver.invalid.{i}", r, el, err, 422, "validation_failed")

    # package names
    for name in ("a", "0", "a-1", "libz", "a" + "b" * 63):
        r, el, err = release(c, name, "1.0.0", day=0)
        S.req("name.valid." + name[:10] + str(len(name)), r, el, err, 201)
    for i, name in enumerate(["", "-a", "A", "a_b", "a.b", "a b",
                              "a" + "b" * 64, "a/b", "é"]):
        r, el, err = release(c, name, "1.0.0", day=0)
        S.err(f"name.invalid.{i}", r, el, err, 422, "validation_failed")

    # ids in advisory body
    for aid in ("A", "A1", "a.b_c:d-e", "X" * 64):
        r, el, err = advise(c, aid=aid, package="ids", ranges=[{"introduced": None,
                                                               "fixed": "1.0.0"}], day=0)
        S.req("id.valid." + aid[:8] + str(len(aid)), r, el, err, 201)
    for i, aid in enumerate(["", "a b", "a/b", "a@b", "X" * 65, "a\n"]):
        r, el, err = advise(c, aid=aid, package="ids", ranges=[{"introduced": None,
                                                               "fixed": "1.0.0"}], day=0)
        S.err(f"id.invalid.{i}", r, el, err, 422, "validation_failed")

    # ranges
    ok_ranges = [
        [{"introduced": None, "fixed": None}],
        [{"introduced": "1.0.0", "fixed": None}],
        [{"introduced": None, "fixed": "1.0.0"}],
        [{"introduced": "1.0.0", "fixed": "1.2.0"}],
        [{"introduced": "1.0.0", "fixed": "2.0.0"}] * 10,
    ]
    for i, ranges in enumerate(ok_ranges):
        r, el, err = advise(c, aid=f"R{i}", package="rng", ranges=ranges, day=0)
        S.req(f"range.valid.{i}", r, el, err, 201)
    bad_ranges = [
        [],
        [{"introduced": "1.0.0", "fixed": "1.0.0"}],
        [{"introduced": "1.2.0", "fixed": "1.0.0"}],
        [{"introduced": "1.0.0", "fixed": "1.2.0"}] * 11,
        [{"introduced": "1.0.0"}],
        [{"fixed": "1.2.0"}],
        [{"introduced": "1.0.0", "fixed": "1.2.0", "extra": 1}],
        [{"introduced": "bad", "fixed": "1.2.0"}],
        [{"introduced": None, "fixed": "1.0.0"}, "not-object"],
        "not-list",
        [{"introduced": "1.0.0", "fixed": 1}],
    ]
    for i, ranges in enumerate(bad_ranges):
        r, el, err = advise(c, aid=f"BR{i}", package="rng", ranges=ranges, day=0)
        S.err(f"range.invalid.{i}", r, el, err, 422, "validation_failed")
    for name, ranges in [
        ("missing_introduced", [{"fixed": "1.2.0"}]),
        ("missing_fixed", [{"introduced": "1.0.0"}]),
        ("missing_both", [{}]),
    ]:
        r, el, err = advise(c, aid="BM-" + name, package="rng", ranges=ranges, day=0)
        S.err("range." + name, r, el, err, 422, "validation_failed")

    # severity / likelihood boundaries
    for sev in (0, 100):
        r, el, err = advise(c, aid=f"S{sev}", package="sev", severity=sev, day=0)
        S.req(f"adv.severity_ok.{sev}", r, el, err, 201)
    for i, sev in enumerate((-1, 101, 75.5, True, "75", None)):
        r, el, err = advise(c, aid=f"Sbad{i}", package="sev", severity=sev, day=0)
        S.err(f"adv.severity_bad.{i}", r, el, err, 422, "validation_failed")
    for like in (0, 1000):
        r, el, err = advise(c, aid=f"L{like}", package="sev", likelihood=like, day=0)
        S.req(f"adv.likelihood_ok.{like}", r, el, err, 201)
    for i, like in enumerate((-1, 1001, 1.5, True, "100", None)):
        r, el, err = advise(c, aid=f"Lbad{i}", package="sev", likelihood=like, day=0)
        S.err(f"adv.likelihood_bad.{i}", r, el, err, 422, "validation_failed")

    # day validation across endpoints
    r, el, err = advise(c, aid="D0", package="day", day=0)
    S.req("day.setup", r, el, err, 201)
    bad_days = [-1, 1.5, "0", True, None]
    for i, d in enumerate(bad_days):
        r, el, err = release(c, "daypkg", "1.0.0", day=d)
        S.err(f"day.release_bad.{i}", r, el, err, 422, "validation_failed")
        r, el, err = advise(c, aid=f"DB{i}", package="day", day=d)
        S.err(f"day.advisory_bad.{i}", r, el, err, 422, "validation_failed")
        r, el, err = flag(c, "D0", day=d)
        S.err(f"day.flag_bad.{i}", r, el, err, 422, "validation_failed")
        r, el, err = scan(c, "d1", day=d)
        S.err(f"day.scan_bad.{i}", r, el, err, 422, "validation_failed")
        r, el, err = change(c, "d1", {"day": d, "criticality": 2})
        S.err(f"day.change_bad.{i}", r, el, err, 422, "validation_failed")
        r, el, err = new_token(c, {"team_id": "t1", "token": f"dt{i}", "day": d})
        S.err(f"day.token_bad.{i}", r, el, err, 422, "validation_failed")
        r, el, err = plan(c, day=d, slots=1)
        S.err(f"day.plan_bad.{i}", r, el, err, 422, "validation_failed")

    # missing day
    for name, path, tok, body in [
        ("release", "/releases", FEED, {"package": "md", "version": "1.0.0"}),
        ("advisory", "/advisories", FEED, {"advisory_id": "MD", "package": "md",
                                           "ranges": [{"introduced": None, "fixed": "1.0.0"}],
                                           "severity": 1, "likelihood": 1}),
        ("exploited", "/advisories/D0/exploited", FEED, {}),
        ("scan", "/deployments/d1/scans", SCANNER, {"packages": []}),
        ("change", "/deployments/d1/changes", OPS, {"criticality": 2}),
        ("tokens", "/tokens", OPS, {"team_id": "t1", "token": "md-tok"}),
        ("plan", "/plans", OPS, {"slots": 1}),
    ]:
        r, el, err = c.post(path, token=tok, body=body, key=key())
        S.err("day.missing." + name, r, el, err, 422, "validation_failed")


def section_tokens(S, c):
    must_reset(S, c)
    r, el, err = new_token(c, {"team_id": "t1", "token": "t1-new", "day": 0})
    body = S.ok_json("token.rotate_team_200", r, el, err, 200)
    S.check("token.rotate_team_body",
            isinstance(body, dict) and body.get("token") == {"team_id": "t1", "day": 0},
            f"got {body}")
    S.check("token.response_hides_token", r is not None and "t1-new" not in r.text,
            f"response leaked token: {r.text if r else None}")
    r, el, err = c.get("/deployments/d1", token=T1)
    S.err("token.old_unknown_after_rotate", r, el, err, 401, "unauthenticated")
    r, el, err = c.get("/deployments/d1", token="t1-new")
    S.req("token.new_works", r, el, err, 200)

    # taken tokens include previously held
    for i, body in enumerate([
        {"team_id": "t2", "token": T1, "day": 0},
        {"team_id": "t2", "token": "t1-new", "day": 0},
        {"role": "feed", "token": FEED, "day": 0},
    ]):
        r, el, err = new_token(c, body)
        S.err(f"token.taken.{i}", r, el, err, 409, "token_taken")

    r, el, err = new_token(c, {"team_id": "zz", "token": "fresh-token-zz", "day": 0})
    S.err("token.unknown_team_404", r, el, err, 404, "not_found")

    bad_bodies = [
        {"team_id": "t1", "role": "feed", "token": "x1", "day": 0},
        {"token": "x2", "day": 0},
        {"team_id": "t1", "token": "x3", "day": 0, "extra": 1},
        {"role": "ops", "token": "x4", "day": 0},
        {"team_id": "t1", "day": 0},
        {"team_id": "t1", "token": "", "day": 0},
        {"role": "feed", "team_id": "t1", "token": "x5", "day": 0},
    ]
    for i, body in enumerate(bad_bodies):
        r, el, err = new_token(c, body)
        S.err(f"token.bad_body.{i}", r, el, err, 422, "validation_failed")

    # feed and scanner rotation
    r, el, err = new_token(c, {"role": "feed", "token": "feed-new", "day": 0})
    body = S.ok_json("token.rotate_feed_200", r, el, err, 200)
    S.check("token.rotate_feed_hides_token", r is not None and "feed-new" not in r.text,
            f"response leaked token: {r.text if r else None}")
    r, el, err = release(c, "libz", "1.0.0", day=0, token=FEED)
    S.err("token.old_feed_unknown", r, el, err, 401, "unauthenticated")
    r, el, err = release(c, "libz", "1.0.0", day=0, token="feed-new")
    S.req("token.new_feed_works", r, el, err, 201)
    r, el, err = new_token(c, {"role": "scanner", "token": "scanner-new", "day": 0})
    body = S.ok_json("token.rotate_scanner_200", r, el, err, 200)

    # idempotency key scoped to caller and survives rotation
    must_reset(S, c)
    k = key()
    r, el, err = advise(c, aid="ROT", day=0, k=k)
    first = S.ok_json("token.idem_rotation_first", r, el, err, 201)
    r, el, err = new_token(c, {"role": "feed", "token": "feed-rot", "day": 0})
    S.req("token.idem_rotation_rotate", r, el, err, 200)
    r, el, err = advise(c, aid="ROT", day=0, token="feed-rot", k=k)
    replay = S.ok_json("token.idem_rotation_replay", r, el, err, 201)
    S.check("token.idem_rotation_replay_same_body", replay == first,
            f"first={first} replay={replay}")
    r, el, err = advise(c, aid="ROT2", day=0, token="feed-rot", k=k)
    S.err("token.idem_rotation_reuse", r, el, err, 409, "idempotency_key_reuse")
    r, el, err = c.get("/advisories/ROT", token=OPS)
    S.req("token.idem_rotation_once", r, el, err, 200)


def section_releases_advisories(S, c):
    must_reset(S, c)
    r, el, err = release(c, "libz", "1.2.0", day=0)
    body = S.ok_json("release.201", r, el, err, 201)
    rel = (body or {}).get("release", {})
    S.check("release.body",
            rel.get("package") == "libz" and rel.get("version") == "1.2.0"
            and rel.get("day") == 0, f"got {body}")
    r, el, err = release(c, "libz", "1.2.0", day=0)
    S.err("release.already_released", r, el, err, 409, "already_released")

    r, el, err = c.get("/summary", token=OPS)
    S.req("release.summary", r, el, err, 200)

    # advisory with no release, response shape
    r, el, err = advise(c, aid="A1", package="libz",
                        ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}],
                        severity=75, likelihood=120, day=3)
    body = S.ok_json("advisory.201", r, el, err, 201)
    adv = (body or {}).get("advisory", {})
    S.check("advisory.body",
            adv.get("advisory_id") == "A1" and adv.get("package") == "libz"
            and adv.get("ranges") == [{"introduced": "1.0.0", "fixed": "1.2.0"}]
            and adv.get("severity") == 75 and adv.get("likelihood") == 120
            and adv.get("published_day") == 3 and adv.get("exploited_day") is None,
            f"got {body}")
    r, el, err = advise(c, aid="A1", day=3)
    S.err("advisory.already_exists", r, el, err, 409, "already_exists")

    r, el, err = c.get("/advisories/A1", token=OPS)
    body = S.ok_json("advisory.get_ops", r, el, err, 200)
    S.check("advisory.get_shape", isinstance(body, dict) and body.get("advisory") == adv,
            f"got {body}")
    r, el, err = c.get("/advisories/NOPE", token=OPS)
    S.err("advisory.get_unknown_404", r, el, err, 404, "not_found")

    # package with no release is allowed
    r, el, err = advise(c, aid="NREL", package="future-pkg", day=3)
    S.req("advisory.package_no_release_ok", r, el, err, 201)

    # exploited
    r, el, err = flag(c, "A1", day=9)
    body = S.ok_json("advisory.exploit_200", r, el, err, 200)
    flagged = (body or {}).get("advisory", {})
    S.check("advisory.exploit_body",
            flagged.get("exploited_day") == 9 and flagged.get("advisory_id") == "A1"
            and flagged.get("published_day") == 3, f"got {body}")
    r, el, err = flag(c, "A1", day=9)
    S.err("advisory.already_exploited", r, el, err, 409, "already_exploited")
    r, el, err = flag(c, "NOPE", day=9)
    S.err("advisory.exploit_unknown_404", r, el, err, 404, "not_found")
    r, el, err = flag(c, "NREL", day=5)
    S.err("advisory.exploit_stale_before_already", r, el, err, 409, "stale_time")

    # exposure opens on advisory publication day when scan happened earlier
    must_reset(S, c)
    release(c, "libz", "1.0.0", day=0)
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0)
    r, el, err = c.get("/exposures", token=OPS)
    body = S.ok_json("exposure.before_advisory_empty", r, el, err, 200)
    S.check("exposure.before_advisory_empty.list", body == {"exposures": [], "has_more": False},
            f"got {body}")
    advise(c, "A1", package="libz", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}],
           severity=75, day=3)
    r, el, err = c.get("/exposures", token=OPS)
    body = S.ok_json("exposure.opens_on_advisory_day", r, el, err, 200)
    exps = (body or {}).get("exposures", [])
    S.check("exposure.opens_on_advisory_day.opened3",
            len(exps) == 1 and exps[0].get("opened_day") == 3
            and exps[0].get("fix_by") == 33, f"got {body}")

    # ranges boundary semantics
    must_reset(S, c)
    for v in ("1.0.0", "1.2.0", "1.3.0", "2.0.0"):
        release(c, "libz", v, day=0)
    advise(c, "B1", package="libz", ranges=[{"introduced": "1.2.0", "fixed": "2.0.0"}],
           severity=50, day=0)
    for did, v in (("d1", "1.0.0"), ("d2", "1.2.0"), ("d3", "2.0.0")):
        scan(c, did, [{"package": "libz", "version": v}], day=0)
    r, el, err = c.get("/exposures", token=OPS)
    body = S.ok_json("range.semantics_list", r, el, err, 200)
    ids = sorted(e["deployment_id"] for e in (body or {}).get("exposures", []))
    S.check("range.semantics_inside_only", ids == ["d2"], f"expected ['d2'], got {ids}")


def section_deployments(S, c):
    must_reset(S, c)
    for v in ("1.0.0", "1.2.0"):
        release(c, "libz", v, day=0)
        release(c, "alib", v, day=0)
    r, el, err = c.get("/deployments/d1", token=T1)
    body = S.ok_json("dep.before_scan", r, el, err, 200)
    dep = (body or {}).get("deployment", {})
    S.check("dep.before_scan.shape",
            dep.get("deployment_id") == "d1" and dep.get("team_id") == "t1"
            and dep.get("criticality") == 3 and dep.get("windows") == [0]
            and dep.get("packages") == [] and dep.get("last_scan_day") is None,
            f"got {body}")

    r, el, err = scan(c, "d1", [{"package": "libz", "version": "1.0.0"},
                                {"package": "alib", "version": "1.2.0"}], day=4)
    body = S.ok_json("scan.200", r, el, err, 200)
    dep = (body or {}).get("deployment", {})
    S.check("scan.body",
            dep.get("last_scan_day") == 4
            and dep.get("packages") == [{"package": "alib", "version": "1.2.0"},
                                        {"package": "libz", "version": "1.0.0"}],
            f"got {body}")

    # replace & empty
    r, el, err = scan(c, "d1", [{"package": "libz", "version": "1.2.0"}], day=5)
    body = S.ok_json("scan.replace", r, el, err, 200)
    dep = (body or {}).get("deployment", {})
    S.check("scan.replace.packages",
            dep.get("packages") == [{"package": "libz", "version": "1.2.0"}]
            and dep.get("last_scan_day") == 5, f"got {body}")
    r, el, err = scan(c, "d1", [], day=6)
    body = S.ok_json("scan.empty", r, el, err, 200)
    dep = (body or {}).get("deployment", {})
    S.check("scan.empty.packages", dep.get("packages") == [] and dep.get("last_scan_day") == 6,
            f"got {body}")

    # duplicate package, unknown release, validation before unknown_release
    for name, pkgs in [
        ("dup_same", [{"package": "libz", "version": "1.0.0"},
                      {"package": "libz", "version": "1.0.0"}]),
        ("dup_diff", [{"package": "libz", "version": "1.0.0"},
                      {"package": "libz", "version": "1.2.0"}]),
    ]:
        r, el, err = scan(c, "d1", pkgs, day=0)
        S.err("scan." + name, r, el, err, 422, "validation_failed")
    r, el, err = scan(c, "d1", [{"package": "unknown", "version": "1.0.0"}], day=6)
    S.err("scan.unknown_package_409", r, el, err, 409, "unknown_release")
    r, el, err = scan(c, "d1", [{"package": "libz", "version": "9.9.9"}], day=6)
    S.err("scan.unknown_version_409", r, el, err, 409, "unknown_release")
    r, el, err = scan(c, "d1", [{"package": "unknown", "version": "bad"}], day=6)
    S.err("scan.validation_before_unknown_release", r, el, err, 422, "validation_failed")
    r, el, err = scan(c, "d999", day=6)
    S.err("scan.unknown_deployment_404", r, el, err, 404, "not_found")

    # changes
    r, el, err = change(c, "d1", {"day": 7, "criticality": 5})
    body = S.ok_json("change.criticality", r, el, err, 200)
    S.check("change.criticality.value", (body or {}).get("deployment", {}).get("criticality") == 5,
            f"got {body}")
    r, el, err = change(c, "d1", {"day": 7, "windows": [1, 4]})
    body = S.ok_json("change.windows", r, el, err, 200)
    S.check("change.windows.value", (body or {}).get("deployment", {}).get("windows") == [1, 4],
            f"got {body}")
    r, el, err = c.get("/deployments/d1", token=T1)
    body = S.ok_json("change.persisted", r, el, err, 200)
    dep = (body or {}).get("deployment", {})
    S.check("change.persisted.values",
            dep.get("criticality") == 5 and dep.get("windows") == [1, 4], f"got {body}")

    for name, body in [
        ("neither", {"day": 7}),
        ("extra", {"day": 7, "criticality": 2, "extra": 1}),
        ("bad_crit", {"day": 7, "criticality": 9}),
        ("bad_windows", {"day": 7, "windows": []}),
    ]:
        r, el, err = change(c, "d1", body)
        S.err("change.invalid_" + name, r, el, err, 422, "validation_failed")
    r, el, err = change(c, "d404", {"day": 7, "criticality": 2})
    S.err("change.unknown_404", r, el, err, 404, "not_found")
    r, el, err = change(c, "d1", {"day": 6, "criticality": 2})
    S.err("change.stale", r, el, err, 409, "stale_time")

    # change affects plan windows from change day on
    must_reset(S, c)
    release(c, "libz", "1.0.0", day=0)
    release(c, "libz", "1.2.0", day=0)
    advise(c, "A1", package="libz", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}],
           severity=75, day=0)
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0)
    # d1 windows [0]; change to [3] on day 2
    change(c, "d1", {"day": 2, "windows": [3]})
    r, el, err = plan(c, day=3, slots=5)
    body = S.ok_json("change.windows_plan_new", r, el, err, 201)
    ups = (body or {}).get("plan", {}).get("upgrades", [])
    S.check("change.windows_plan_new.includes_d1",
            any(u.get("deployment_id") == "d1" for u in ups), f"got {body}")

    # change affects summary weight from change day, not fix_by
    must_reset(S, c)
    release(c, "libz", "1.0.0", day=0)
    advise(c, "A1", package="libz", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}],
           severity=50, day=0)
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0)
    r, el, err = c.get("/summary", token=OPS)
    body = S.ok_json("change.weight_before", r, el, err, 200)
    S.check("change.weight_before.150", (body or {}).get("risk") == 3 * 50, f"got {body}")
    change(c, "d1", {"day": 2, "criticality": 5})
    r, el, err = c.get("/exposures", token=OPS)
    body = S.ok_json("change.fixby_unchanged_list", r, el, err, 200)
    exps = (body or {}).get("exposures", [])
    S.check("change.fixby_unchanged",
            len(exps) == 1 and exps[0].get("fix_by") == 90, f"got {body}")
    r, el, err = c.get("/summary", token=OPS)
    body = S.ok_json("change.weight_after", r, el, err, 200)
    S.check("change.weight_after.250", (body or {}).get("risk") == 5 * 50, f"got {body}")


def section_exposures(S, c):
    # fix_by boundaries
    for sev, want in ((100, 7), (90, 7), (89, 30), (70, 30), (69, 90),
                      (40, 90), (39, 180), (0, 180)):
        must_reset(S, c)
        release(c, "libz", "1.0.0", day=0)
        advise(c, "A1", package="libz", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}],
               severity=sev, day=0)
        scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0)
        r, el, err = c.get("/exposures", token=OPS)
        body = S.ok_json(f"exp.fixby_setup_{sev}", r, el, err, 200)
        exps = (body or {}).get("exposures", [])
        S.check(f"exp.fixby_{sev}_{want}",
                len(exps) == 1 and exps[0].get("fix_by") == want, f"got {body}")

    # overdue boundary
    must_reset(S, c)
    release(c, "libz", "1.0.0", day=0)
    advise(c, "A1", package="libz", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}],
           severity=90, day=0)  # fix_by 7
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0)
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=7)
    r, el, err = c.get("/exposures", token=OPS)
    body = S.ok_json("exp.overdue_day7_list", r, el, err, 200)
    exps = (body or {}).get("exposures", [])
    S.check("exp.not_overdue_at_fixby",
            len(exps) == 1 and exps[0].get("overdue") is False, f"got {body}")
    r, el, err = c.get("/summary", token=OPS)
    body = S.ok_json("exp.summary_day7", r, el, err, 200)
    S.check("exp.summary_day7.no_overdue",
            (body or {}).get("day") == 7 and (body or {}).get("overdue") == 0,
            f"got {body}")
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=8)
    r, el, err = c.get("/exposures", token=OPS)
    body = S.ok_json("exp.overdue_day8_list", r, el, err, 200)
    exps = (body or {}).get("exposures", [])
    S.check("exp.overdue_at_fixby_plus1",
            len(exps) == 1 and exps[0].get("overdue") is True, f"got {body}")
    r, el, err = c.get("/summary", token=OPS)
    body = S.ok_json("exp.summary_day8", r, el, err, 200)
    S.check("exp.summary_day8.overdue1",
            (body or {}).get("overdue") == 1, f"got {body}")

    # ordering and pagination
    must_reset(S, c, {
        "teams": [{"team_id": "t1", "token": T1}],
        "deployments": [
            {"deployment_id": d, "team_id": "t1", "criticality": 2, "windows": list(range(7))}
            for d in ("d2", "d10", "d1")
        ],
        "feed_token": FEED, "scanner_token": SCANNER, "ops_token": OPS,
    })
    release(c, "libz", "1.0.0", day=0)
    for aid in ("A2", "A10"):
        advise(c, aid=aid, package="libz", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}],
               severity=50, day=0)
    for did in ("d2", "d10", "d1"):
        scan(c, did, [{"package": "libz", "version": "1.0.0"}], day=0)
    r, el, err = c.get("/exposures", token=OPS)
    body = S.ok_json("exp.order_list", r, el, err, 200)
    pairs = [(e["deployment_id"], e["advisory_id"]) for e in (body or {}).get("exposures", [])]
    S.check("exp.order_lexicographic",
            pairs == [("d1", "A10"), ("d1", "A2"), ("d10", "A10"),
                      ("d10", "A2"), ("d2", "A10"), ("d2", "A2")],
            f"got {pairs}")

    r, el, err = c.get("/exposures", token=OPS, params={"limit": 2})
    body = S.ok_json("exp.limit2", r, el, err, 200)
    exps = (body or {}).get("exposures", [])
    S.check("exp.limit2.page",
            len(exps) == 2 and exps[0]["deployment_id"] == "d1"
            and (body or {}).get("has_more") is True, f"got {body}")
    last = exps[-1]
    after = f"{last['deployment_id']}/{last['advisory_id']}"
    r, el, err = c.get("/exposures", token=OPS, params={"limit": 2, "after": after})
    body = S.ok_json("exp.after_page", r, el, err, 200)
    exps2 = (body or {}).get("exposures", [])
    S.check("exp.after_page.continues",
            len(exps2) == 2 and (exps2[0]["deployment_id"], exps2[0]["advisory_id"])
            == ("d10", "A10") and (exps2[1]["deployment_id"], exps2[1]["advisory_id"])
            == ("d10", "A2"), f"got {body}")
    r, el, err = c.get("/exposures", token=OPS, params={"after": "d2/A2"})
    body = S.ok_json("exp.after_last", r, el, err, 200)
    S.check("exp.after_last.empty",
            body == {"exposures": [], "has_more": False}, f"got {body}")
    r, el, err = c.get("/exposures", token=OPS, params={"after": "a/b"})
    body = S.ok_json("exp.after_before_all", r, el, err, 200)
    S.check("exp.after_before_all.all",
            len((body or {}).get("exposures", [])) == 6, f"got {body}")

    for name, params in [
        ("limit0", {"limit": 0}), ("limit501", {"limit": 501}),
        ("limit_negative", {"limit": -1}), ("limit_text", {"limit": "abc"}),
        ("limit_float", {"limit": 1.5}),
        ("after_no_slash", {"after": "abc"}), ("after_many_slashes", {"after": "a/b/c"}),
        ("after_empty_dep", {"after": "/A1"}), ("after_empty_adv", {"after": "d1/"}),
        ("after_bad_id", {"after": "bad id/A1"}), ("after_empty", {"after": ""}),
    ]:
        r, el, err = c.get("/exposures", token=OPS, params=params)
        S.err("exp.filter_invalid_" + name, r, el, err, 422, "validation_failed")

    # deployment filter
    r, el, err = c.get("/exposures", token=OPS, params={"deployment_id": "d10"})
    body = S.ok_json("exp.filter_dep", r, el, err, 200)
    exps = (body or {}).get("exposures", [])
    S.check("exp.filter_dep.only",
            len(exps) == 2 and all(e["deployment_id"] == "d10" for e in exps), f"got {body}")
    r, el, err = c.get("/exposures", token=T1, params={"deployment_id": "d10"})
    S.req("exp.filter_own_team", r, el, err, 200)
    r, el, err = c.get("/exposures", token=OPS, params={"deployment_id": "zz"})
    S.err("exp.filter_unknown_404", r, el, err, 404, "not_found")
    # team filter another team's deployment
    must_reset(S, c)
    r, el, err = c.get("/exposures", token=T1, params={"deployment_id": "d2"})
    S.err("exp.filter_other_team_404", r, el, err, 404, "not_found")
    r, el, err = c.get("/exposures", token=T1)
    S.req("exp.no_filter_team_ok", r, el, err, 200)

    # default 100 + has_more
    b = {
        "teams": [{"team_id": "t1", "token": T1}],
        "deployments": [
            {"deployment_id": f"d{i:03}", "team_id": "t1", "criticality": 2,
             "windows": list(range(7))} for i in range(40)
        ],
        "feed_token": FEED, "scanner_token": SCANNER, "ops_token": OPS,
    }
    must_reset(S, c, b)
    release(c, "libz", "1.0.0", day=0)
    for aid in ("A1", "A2", "A3"):
        advise(c, aid=aid, package="libz",
               ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}], severity=50, day=0)
    for i in range(40):
        scan(c, f"d{i:03}", [{"package": "libz", "version": "1.0.0"}], day=0)
    r, el, err = c.get("/exposures", token=OPS)
    body = S.ok_json("exp.default_limit", r, el, err, 200)
    exps = (body or {}).get("exposures", [])
    S.check("exp.default_limit.100_have_more",
            len(exps) == 100 and (body or {}).get("has_more") is True,
            f"len={len(exps)} has_more={(body or {}).get('has_more')}")
    r, el, err = c.get("/exposures", token=OPS, params={"limit": 500})
    body = S.ok_json("exp.limit500", r, el, err, 200)
    S.check("exp.limit500.all",
            len((body or {}).get("exposures", [])) == 120
            and (body or {}).get("has_more") is False, f"got len={len((body or {}).get('exposures', []))}")

    # close and reopen creates a new exposure with new fix_by
    must_reset(S, c)
    for v in ("1.0.0", "1.2.0"):
        release(c, "libz", v, day=0)
    advise(c, "A1", package="libz", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}],
           severity=75, day=0)
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0)
    scan(c, "d1", [{"package": "libz", "version": "1.2.0"}], day=5)
    r, el, err = c.get("/exposures", token=OPS)
    body = S.ok_json("exp.closed", r, el, err, 200)
    S.check("exp.closed.empty", (body or {}).get("exposures") == [], f"got {body}")
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=10)
    r, el, err = c.get("/exposures", token=OPS)
    body = S.ok_json("exp.reopened", r, el, err, 200)
    exps = (body or {}).get("exposures", [])
    S.check("exp.reopened.new",
            len(exps) == 1 and exps[0].get("opened_day") == 10
            and exps[0].get("fix_by") == 40, f"got {body}")

    # full exposure shape and version field
    r, el, err = c.get("/exposures", token=OPS)
    body = S.ok_json("exp.full_list", r, el, err, 200)
    exps = (body or {}).get("exposures", [])
    if exps:
        e = exps[0]
        S.check("exp.full_shape",
                e.get("deployment_id") == "d1" and e.get("advisory_id") == "A1"
                and e.get("package") == "libz" and e.get("version") == "1.0.0"
                and e.get("opened_day") == 10 and e.get("fix_by") == 40
                and e.get("exploited") is False and e.get("overdue") is False,
                f"got {e}")


def setup_exposure_world(S, c, *, deployments=1, packages=("libz",),
                         versions=("1.0.0", "1.2.0"), ranges=None, severity=75,
                         windows=None, criticality=3):
    windows = windows or list(range(7))
    body = {
        "teams": [{"team_id": "t1", "token": T1}],
        "deployments": [
            {"deployment_id": f"d{i + 1}", "team_id": "t1", "criticality": criticality,
             "windows": list(windows)} for i in range(deployments)
        ],
        "feed_token": FEED, "scanner_token": SCANNER, "ops_token": OPS,
    }
    must_reset(S, c, body)
    for p in packages:
        for v in versions:
            release(c, p, v, day=0)
    ranges = ranges or [{"introduced": "1.0.0", "fixed": "1.2.0"}]
    advise(c, "A1", package=packages[0], ranges=ranges, severity=severity, day=0)
    for i in range(deployments):
        scan(c, f"d{i + 1}", [{"package": p, "version": "1.0.0"} for p in packages], day=0)


def section_plans(S, c):
    # validation
    must_reset(S, c)
    r, el, err = plan(c, day=0, slots=0)
    body = S.ok_json("plan.slots0", r, el, err, 201)
    S.check("plan.slots0.empty",
            (body or {}).get("plan") == {"day": 0, "slots": 0, "upgrades": []},
            f"got {body}")
    for name, body in [
        ("slots1001", {"day": 1, "slots": 1001}),
        ("slots_neg", {"day": 1, "slots": -1}),
        ("slots_text", {"day": 1, "slots": "1"}),
        ("slots_float", {"day": 1, "slots": 1.5}),
        ("slots_bool", {"day": 1, "slots": True}),
        ("missing_slots", {"day": 1}),
        ("extra", {"day": 1, "slots": 1, "extra": 1}),
    ]:
        r, el, err = c.post("/plans", token=OPS, body=body, key=key())
        S.err("plan.invalid_" + name, r, el, err, 422, "validation_failed")
    r, el, err = plan(c, day=1000, slots=1000)
    S.req("plan.slots1000_boundary", r, el, err, 201)

    # one plan per day; stale before already_planned; plan raises highest day
    must_reset(S, c)
    r, el, err = plan(c, day=7, slots=1)
    body = S.ok_json("plan.first_day7", r, el, err, 201)
    S.check("plan.shape",
            (body or {}).get("plan") == {"day": 7, "slots": 1, "upgrades": []},
            f"got {body}")
    r, el, err = c.get("/summary", token=OPS)
    body = S.ok_json("plan.raises_day", r, el, err, 200)
    S.check("plan.raises_day.7", (body or {}).get("day") == 7, f"got {body}")
    r, el, err = plan(c, day=7, slots=2)
    S.err("plan.already_planned", r, el, err, 409, "already_planned")
    r, el, err = plan(c, day=6, slots=1)
    S.err("plan.stale_before_already_planned", r, el, err, 409, "stale_time")

    # rule 3: windows
    setup_exposure_world(S, c, deployments=1, windows=[0])
    r, el, err = plan(c, day=1, slots=5)
    body = S.ok_json("plan.window_excluded", r, el, err, 201)
    S.check("plan.window_excluded.empty",
            (body or {}).get("plan", {}).get("upgrades") == [], f"got {body}")

    setup_exposure_world(S, c, deployments=1, windows=[0])
    r, el, err = plan(c, day=3, slots=5)
    body = S.ok_json("plan.window_not_day3", r, el, err, 201)
    S.check("plan.window_not_day3.empty",
            (body or {}).get("plan", {}).get("upgrades") == [], f"got {body}")

    setup_exposure_world(S, c, deployments=1, windows=[3])
    r, el, err = plan(c, day=3, slots=5)
    body = S.ok_json("plan.window_day3", r, el, err, 201)
    ups = (body or {}).get("plan", {}).get("upgrades", [])
    S.check("plan.window_day3.has_upgrade", len(ups) == 1 and ups[0]["deployment_id"] == "d1",
            f"got {body}")

    # plan day modulo 7
    setup_exposure_world(S, c, deployments=1, windows=[0])
    r, el, err = plan(c, day=7, slots=5)
    body = S.ok_json("plan.window_mod7_day7", r, el, err, 201)
    ups = (body or {}).get("plan", {}).get("upgrades", [])
    S.check("plan.window_mod7_day7.has_upgrade",
            len(ups) == 1 and ups[0]["deployment_id"] == "d1", f"got {body}")

    # plan changes nothing running
    r, el, err = c.get("/deployments/d1", token=OPS)
    body = S.ok_json("plan.unchanged_deployment", r, el, err, 200)
    S.check("plan.unchanged_deployment.packages",
            (body or {}).get("deployment", {}).get("packages")
            == [{"package": "libz", "version": "1.0.0"}], f"got {body}")

    # rule 4: must include a closing upgrade when available
    setup_exposure_world(S, c, versions=("1.0.0", "1.1.0", "1.2.0", "1.3.0"))
    r, el, err = plan(c, day=0, slots=5)
    body = S.ok_json("plan.rule4_closing", r, el, err, 201)
    ups = (body or {}).get("plan", {}).get("upgrades", [])
    good = (len(ups) == 1 and ups[0]["deployment_id"] == "d1"
            and ups[0]["package"] == "libz"
            and tuple(map(int, ups[0]["version"].split("."))) >= (1, 2, 0))
    S.check("plan.rule4_closing.present", good, f"got {body}")

    # no newer version closes -> no upgrade (1.1.0 inside range, 0.9.0 older)
    setup_exposure_world(S, c, versions=("0.9.0", "1.0.0", "1.1.0"))
    r, el, err = plan(c, day=0, slots=5)
    body = S.ok_json("plan.rule4_none_closes", r, el, err, 201)
    ups = (body or {}).get("plan", {}).get("upgrades", [])
    S.check("plan.rule4_none_closes.empty", ups == [], f"got {body}")

    # slots cap and unique deployment+package
    setup_exposure_world(S, c, deployments=3, versions=("1.0.0", "1.2.0"))
    r, el, err = plan(c, day=0, slots=2)
    body = S.ok_json("plan.slots_cap", r, el, err, 201)
    ups = (body or {}).get("plan", {}).get("upgrades", [])
    pairs = [(u.get("deployment_id"), u.get("package")) for u in ups]
    S.check("plan.slots_cap.count", len(ups) == 2, f"got {body}")
    S.check("plan.slots_cap.unique_pairs", len(set(pairs)) == len(pairs), f"got {pairs}")
    S.check("plan.slots_cap.all_close",
            all(u.get("version") == "1.2.0" for u in ups), f"got {ups}")

    # fewer than slots: must not pad with non-closing upgrades
    setup_exposure_world(S, c, deployments=2, versions=("1.0.0", "1.2.0", "1.3.0"))
    r, el, err = plan(c, day=0, slots=5)
    body = S.ok_json("plan.rule4_no_padding", r, el, err, 201)
    ups = (body or {}).get("plan", {}).get("upgrades", [])
    S.check("plan.rule4_no_padding.count2", len(ups) == 2, f"got {body}")

    # one upgrade per deployment+package with two advisories on same package
    must_reset(S, c, {
        "teams": [{"team_id": "t1", "token": T1}],
        "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 3,
                         "windows": list(range(7))}],
        "feed_token": FEED, "scanner_token": SCANNER, "ops_token": OPS,
    })
    for v in ("1.0.0", "1.2.0"):
        release(c, "libz", v, day=0)
    advise(c, "A1", package="libz", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}], day=0)
    advise(c, "A2", package="libz", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}], day=0)
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0)
    r, el, err = plan(c, day=0, slots=5)
    body = S.ok_json("plan.one_per_dep_pkg", r, el, err, 201)
    ups = (body or {}).get("plan", {}).get("upgrades", [])
    S.check("plan.one_per_dep_pkg.count1",
            len(ups) == 1 and ups[0]["deployment_id"] == "d1"
            and ups[0]["package"] == "libz" and ups[0]["version"] == "1.2.0",
            f"got {body}")

    # two packages same deployment can both upgrade
    must_reset(S, c, {
        "teams": [{"team_id": "t1", "token": T1}],
        "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 3,
                         "windows": list(range(7))}],
        "feed_token": FEED, "scanner_token": SCANNER, "ops_token": OPS,
    })
    for p in ("libz", "libq"):
        for v in ("1.0.0", "1.2.0"):
            release(c, p, v, day=0)
        advise(c, "A-" + p, package=p,
               ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}], day=0)
    scan(c, "d1", [{"package": "libq", "version": "1.0.0"},
                   {"package": "libz", "version": "1.0.0"}], day=0)
    r, el, err = plan(c, day=0, slots=2)
    body = S.ok_json("plan.two_packages_one_dep", r, el, err, 201)
    ups = (body or {}).get("plan", {}).get("upgrades", [])
    S.check("plan.two_packages_one_dep.count2",
            len(ups) == 2 and {u["package"] for u in ups} == {"libq", "libz"}, f"got {body}")

    # numeric version comparison 1.10.0 > 1.9.0
    must_reset(S, c, {
        "teams": [{"team_id": "t1", "token": T1}],
        "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 3,
                         "windows": list(range(7))}],
        "feed_token": FEED, "scanner_token": SCANNER, "ops_token": OPS,
    })
    for v in ("1.9.0", "1.10.0"):
        release(c, "libz", v, day=0)
    advise(c, "A1", package="libz", ranges=[{"introduced": "1.9.0", "fixed": "1.10.0"}],
           severity=75, day=0)
    scan(c, "d1", [{"package": "libz", "version": "1.9.0"}], day=0)
    r, el, err = c.get("/exposures", token=OPS)
    body = S.ok_json("plan.version_numeric_exposed", r, el, err, 200)
    S.check("plan.version_numeric_1_9_exposed",
            len((body or {}).get("exposures", [])) == 1, f"got {body}")
    r, el, err = plan(c, day=0, slots=5)
    body = S.ok_json("plan.version_numeric", r, el, err, 201)
    ups = (body or {}).get("plan", {}).get("upgrades", [])
    S.check("plan.version_numeric.1_10_0",
            len(ups) == 1 and ups[0].get("version") == "1.10.0", f"got {body}")

    # range introduced numeric: 1.9.0 not >= introduced 1.10.0
    must_reset(S, c, {
        "teams": [{"team_id": "t1", "token": T1}],
        "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 3,
                         "windows": list(range(7))}],
        "feed_token": FEED, "scanner_token": SCANNER, "ops_token": OPS,
    })
    release(c, "libz", "1.9.0", day=0)
    advise(c, "A1", package="libz",
           ranges=[{"introduced": "1.10.0", "fixed": "2.0.0"}], day=0)
    scan(c, "d1", [{"package": "libz", "version": "1.9.0"}], day=0)
    r, el, err = c.get("/exposures", token=OPS)
    body = S.ok_json("range.numeric_introduced", r, el, err, 200)
    S.check("range.numeric_introduced.not_exposed",
            (body or {}).get("exposures") == [], f"got {body}")


def section_summary(S, c):
    must_reset(S, c)
    r, el, err = c.get("/summary", token=OPS)
    body = S.ok_json("summary.fresh", r, el, err, 200)
    S.check("summary.fresh.values",
            body == {"day": 0, "open_exposures": 0, "overdue": 0,
                     "exploited_open": 0, "risk": 0}, f"got {body}")

    # exploit factor and overdue factor with boundaries
    must_reset(S, c)
    release(c, "libz", "1.0.0", day=0)
    advise(c, "A1", package="libz", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}],
           severity=50, day=0)  # fix_by 90
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0)
    r, el, err = c.get("/summary", token=OPS)
    body = S.ok_json("summary.day0", r, el, err, 200)
    S.check("summary.day0.risk150",
            (body or {}).get("risk") == 150 and (body or {}).get("open_exposures") == 1
            and (body or {}).get("exploited_open") == 0, f"got {body}")
    flag(c, "A1", day=1)
    r, el, err = c.get("/summary", token=OPS)
    body = S.ok_json("summary.exploited", r, el, err, 200)
    S.check("summary.exploited.risk1500",
            (body or {}).get("risk") == 1500 and (body or {}).get("exploited_open") == 1,
            f"got {body}")
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=90)
    r, el, err = c.get("/summary", token=OPS)
    body = S.ok_json("summary.day90", r, el, err, 200)
    S.check("summary.day90.not_overdue",
            (body or {}).get("overdue") == 0 and (body or {}).get("risk") == 1500,
            f"got {body}")
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=91)
    r, el, err = c.get("/summary", token=OPS)
    body = S.ok_json("summary.day91", r, el, err, 200)
    S.check("summary.day91.overdue_exploited",
            (body or {}).get("overdue") == 1 and (body or {}).get("risk") == 7500,
            f"got {body}")


def section_idempotency(S, c):
    must_reset(S, c)
    release(c, "libz", "1.0.0", day=0)
    release(c, "libz", "1.2.0", day=0)
    advise(c, "A1", package="libz", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}],
           severity=75, day=0)
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0)

    # missing / invalid keys on all seven endpoints
    cases = [
        ("release", "/releases", FEED, {"package": "libq", "version": "1.0.0", "day": 0}),
        ("advisory", "/advisories", FEED, {"advisory_id": "K1", "package": "libq",
                                           "ranges": [{"introduced": None, "fixed": "1.0.0"}],
                                           "severity": 10, "likelihood": 10, "day": 0}),
        ("exploited", "/advisories/A1/exploited", FEED, {"day": 1}),
        ("scan", "/deployments/d1/scans", SCANNER,
         {"day": 1, "packages": [{"package": "libz", "version": "1.0.0"}]}),
        ("change", "/deployments/d1/changes", OPS, {"day": 1, "criticality": 4}),
        ("tokens", "/tokens", OPS, {"team_id": "t1", "token": "tok-k-1", "day": 1}),
        ("plan", "/plans", OPS, {"day": 1, "slots": 1}),
    ]
    # use a fresh reset per case so valid attempts are isolated
    for name, path, token, body in cases:
        must_reset(S, c)
        release(c, "libz", "1.0.0", day=0)
        release(c, "libz", "1.2.0", day=0)
        advise(c, "A1", package="libz",
               ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}], severity=75, day=0)
        scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0)
        r, el, err = c.post(path, token=token, body=body, key=MISSING)
        S.err(f"idem.missing.{name}", r, el, err, 422, "validation_failed")
        r, el, err = c.post(path, token=token, body=body, key="")
        S.err(f"idem.empty.{name}", r, el, err, 422, "validation_failed")
        r, el, err = c.post(path, token=token, body=body, key="k" * 201)
        S.err(f"idem.too_long.{name}", r, el, err, 422, "validation_failed")

    must_reset(S, c)
    r, el, err = release(c, "libz", "1.0.0", day=0, k="a")
    S.req("idem.key_len1_ok", r, el, err, 201)
    r, el, err = release(c, "libz", "1.2.0", day=0, k="b" * 200)
    S.req("idem.key_len200_ok", r, el, err, 201)

    # replay same key/body returns identical response and changes nothing
    must_reset(S, c)
    release(c, "libz", "1.0.0", day=0)
    release(c, "libz", "1.2.0", day=0)
    advise(c, "A1", package="libz", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}],
           severity=75, day=0)
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0)

    k = key()
    r, el, err = advise(c, aid="REP", package="libq",
                        ranges=[{"introduced": None, "fixed": "1.0.0"}], day=0, k=k)
    first = S.ok_json("idem.replay_first", r, el, err, 201)
    first_text = r.text if r is not None else ""
    r, el, err = advise(c, aid="REP", package="libq",
                        ranges=[{"introduced": None, "fixed": "1.0.0"}], day=0, k=k)
    second = S.ok_json("idem.replay_second", r, el, err, 201)
    S.check("idem.replay_same_response", second == first, f"{first} vs {second}")
    r, el, err = advise(c, aid="REP", package="libq",
                        ranges=[{"introduced": None, "fixed": "1.0.0"}], day=0)
    S.err("idem.replay_only_one_state_change", r, el, err, 409, "already_exists")

    # different body same key -> reuse
    r, el, err = advise(c, aid="REP2", package="libq",
                        ranges=[{"introduced": None, "fixed": "1.0.0"}], day=0, k=k)
    S.err("idem.reuse_diff_body", r, el, err, 409, "idempotency_key_reuse")
    # different path same key -> reuse
    r, el, err = release(c, "libq", "1.0.0", day=0, k=k)
    S.err("idem.reuse_diff_path", r, el, err, 409, "idempotency_key_reuse")

    # refusal is replayed too
    k = key()
    r, el, err = release(c, "libz", "1.0.0", day=0, k=k)
    S.err("idem.refusal_first_err", r, el, err, 409, "already_released")
    body1 = r.json() if r is not None else None
    r, el, err = release(c, "libz", "1.0.0", day=0, k=k)
    S.err("idem.refusal_replay", r, el, err, 409, "already_released")
    S.check("idem.refusal_replay_same_body",
            r is not None and body1 is not None and r.json() == body1,
            f"first={body1} replay={r.json() if r is not None else None}")

    # key scoped to caller: same key on different callers is independent
    k = key()
    r, el, err = release(c, "caller-a", "1.0.0", day=0, token=FEED, k=k)
    S.req("idem.scope_feed", r, el, err, 201)
    r, el, err = scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0,
                      token=SCANNER, k=k)
    S.req("idem.scope_scanner_same_key_ok", r, el, err, 200)
    r, el, err = plan(c, day=0, slots=1, token=OPS, k=k)
    S.req("idem.scope_ops_same_key_ok", r, el, err, 201)

    # replay before stale_time
    must_reset(S, c)
    release(c, "libz", "1.0.0", day=0)
    release(c, "libz", "1.2.0", day=0)
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0)
    k = key()
    r, el, err = advise(c, aid="STALE", package="libz",
                        ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}], day=5, k=k)
    first = S.ok_json("idem.stale_first", r, el, err, 201)
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=20)
    r, el, err = advise(c, aid="STALE", package="libz",
                        ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}], day=5, k=k)
    replay = S.ok_json("idem.replay_before_stale", r, el, err, 201)
    S.check("idem.replay_before_stale.same", replay == first, f"{first} vs {replay}")

    # plan replay returns first response and does not create a second plan
    must_reset(S, c)
    k = key()
    r, el, err = plan(c, day=5, slots=3, k=k)
    first = S.ok_json("idem.plan_first", r, el, err, 201)
    scan(c, "d1", [], day=10)
    r, el, err = plan(c, day=5, slots=3, k=k)
    replay = S.ok_json("idem.plan_replay_after_stale", r, el, err, 201)
    S.check("idem.plan_replay_same", replay == first, f"{first} vs {replay}")
    r, el, err = plan(c, day=5, slots=3)
    S.err("idem.plan_new_key_stale_after_advance", r, el, err, 409, "stale_time")

    # token rotation replay does not rotate twice
    must_reset(S, c)
    k = key()
    r, el, err = new_token(c, {"role": "feed", "token": "feed-once", "day": 0}, k=k)
    first = S.ok_json("idem.token_first", r, el, err, 200)
    r, el, err = new_token(c, {"role": "feed", "token": "feed-once", "day": 0}, k=k)
    replay = S.ok_json("idem.token_replay", r, el, err, 200)
    S.check("idem.token_replay_same", replay == first, f"{first} vs {replay}")
    r, el, err = release(c, "libz", "1.0.0", day=0, token="feed-once")
    S.req("idem.token_new_still_valid", r, el, err, 201)

    # invalid body with reused key is validation_failed (body before key reuse)
    must_reset(S, c)
    release(c, "libz", "1.0.0", day=0)
    k = key()
    r, el, err = release(c, "libz", "1.2.0", day=0, k=k)
    S.req("idem.order_setup", r, el, err, 201)
    r, el, err = release(c, "libz", "bad", day=0, k=k)
    S.err("idem.body_before_reuse", r, el, err, 422, "validation_failed")


def section_state_transfer(S, c):
    must_reset(S, c)
    b = {
        "teams": [{"team_id": "t1", "token": T1}],
        "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 3,
                         "windows": list(range(7))}],
        "feed_token": FEED, "scanner_token": SCANNER, "ops_token": OPS,
    }
    must_reset(S, c, b)
    for v in ("1.0.0", "1.2.0", "1.4.0"):
        release(c, "libz", v, day=0)
    r, el, err = advise(c, aid="A1", package="libz",
                        ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}],
                        severity=75, day=1)
    S.req("xfer.setup_advisory", r, el, err, 201)
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=2)
    flag(c, "A1", day=3)
    change(c, "d1", {"day": 4, "criticality": 5})
    new_token(c, {"team_id": "t1", "token": "t1-rotated", "day": 4})
    k = key()
    r, el, err = plan(c, day=5, slots=2, k=k)
    plan_resp = S.ok_json("xfer.setup_plan", r, el, err, 201)
    k2 = key()
    r, el, err = advise(c, aid="A-RESP", package="libq",
                        ranges=[{"introduced": None, "fixed": "1.0.0"}], day=5, k=k2)
    resp_first = S.ok_json("xfer.setup_advisory_key", r, el, err, 201)

    r, el, err = c.get("/_test/export", token=None, timeout=10.0)
    exported = S.ok_json("xfer.export_200", r, el, err, 200)
    S.check("xfer.export_is_object", isinstance(exported, dict), f"got {type(exported)}")

    # wreck state
    must_reset(S, c)
    r, el, err = c.get("/summary", token=OPS)
    pre_export = S.ok_json("xfer.prepare_reset", r, el, err, 200)
    S.check("xfer.state_changed", (pre_export or {}).get("day") == 0, f"got {pre_export}")
    r, el, err = c.post("/_test/import", token=None, body=exported, key=None, timeout=10.0)
    S.req("xfer.import_204", r, el, err, 204)
    S.check("xfer.import_empty_body", r is not None and r.content == b"",
            f"got {r.content[:100] if r is not None else None}")

    r, el, err = c.get("/summary", token=OPS)
    body = S.ok_json("xfer.summary_restored", r, el, err, 200)
    S.check("xfer.summary_restored.values",
            isinstance(body, dict) and body.get("day") == 5
            and body.get("open_exposures") == 1 and body.get("exploited_open") == 1
            and body.get("risk") == 5 * 75 * 10, f"got {body}")

    r, el, err = c.get("/exposures", token=OPS)
    body = S.ok_json("xfer.exposures_restored", r, el, err, 200)
    exps = (body or {}).get("exposures", [])
    S.check("xfer.exposures_restored.shape",
            len(exps) == 1 and exps[0].get("advisory_id") == "A1"
            and exps[0].get("exploited") is True and exps[0].get("fix_by") == 32,
            f"got {body}")
    r, el, err = c.get("/advisories/A-RESP", token=OPS)
    S.req("xfer.advisory_restored", r, el, err, 200)
    r, el, err = c.get("/deployments/d1", token="t1-rotated")
    body = S.ok_json("xfer.deployment_restored_new_token", r, el, err, 200)
    S.check("xfer.deployment_restored.values",
            (body or {}).get("deployment", {}).get("criticality") == 5
            and (body or {}).get("deployment", {}).get("last_scan_day") == 2,
            f"got {body}")
    r, el, err = c.get("/deployments/d1", token=T1)
    S.err("xfer.old_token_unknown", r, el, err, 401, "unauthenticated")

    # highest day / stale_time restored
    r, el, err = release(c, "libz", "1.4.0", day=4)
    S.err("xfer.stale_time_restored", r, el, err, 409, "stale_time")
    # plan already exists
    r, el, err = plan(c, day=5, slots=2)
    S.err("xfer.plan_restored_already_planned", r, el, err, 409, "already_planned")
    r, el, err = plan(c, day=5, slots=2, k=key())
    S.err("xfer.plan_restored_already_planned2", r, el, err, 409, "already_planned")
    # completed responses of §12 restored: replay key k2 same body
    r, el, err = advise(c, aid="A-RESP", package="libq",
                        ranges=[{"introduced": None, "fixed": "1.0.0"}], day=5, k=k2)
    replay = S.ok_json("xfer.idempotency_replay_restored", r, el, err, 201)
    S.check("xfer.idempotency_replay_same", replay == resp_first,
            f"{resp_first} vs {replay}")
    r, el, err = advise(c, aid="A-RESP2", package="libq",
                        ranges=[{"introduced": None, "fixed": "1.0.0"}], day=5, k=k2)
    S.err("xfer.idempotency_reuse_restored", r, el, err, 409, "idempotency_key_reuse")
    # plan replay restored
    r, el, err = plan(c, day=5, slots=2, k=k)
    replay = S.ok_json("xfer.plan_replay_restored", r, el, err, 201)
    S.check("xfer.plan_replay_same", replay == plan_resp, f"{plan_resp} vs {replay}")

    # invalid imports rejected and change nothing
    r, el, err = c.get("/summary", token=OPS)
    before_summary = S.ok_json("xfer.before_invalid_summary", r, el, err, 200)
    for name, kwargs in [
        ("malformed", {"content": b"{"}),
        ("empty_object", {"body": {}}),
        ("array", {"body": []}),
        ("garbage", {"body": {"foo": "bar"}}),
        ("string", {"body": "x"}),
    ]:
        r, el, err = c.post("/_test/import", token=None, key=None, timeout=10.0, **kwargs)
        S.err("xfer.invalid_import_" + name, r, el, err, 422, "validation_failed")
    r, el, err = c.get("/summary", token=OPS)
    body = S.ok_json("xfer.invalid_import_unchanged", r, el, err, 200)
    S.check("xfer.invalid_import_unchanged.state", body == before_summary,
            f"before={before_summary} after={body}")
    r, el, err = c.get("/advisories/A-RESP", token=OPS)
    S.req("xfer.invalid_import_keeps_data", r, el, err, 200)


def section_concurrency(S, c):
    must_reset(S, c)
    release(c, "libz", "1.0.0", day=0)
    advise(c, "A1", package="libz", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}],
           severity=50, day=0)
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=0)

    # 50 concurrent reads under 1s
    def one_get(_):
        cl = Client(c.base_url)
        try:
            r, el, err = cl.get("/summary", token=OPS)
            return r.status_code if r is not None else err, el
        finally:
            cl.close()

    start = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=50) as ex:
        results = list(ex.map(one_get, range(50)))
    total = time.perf_counter() - start
    statuses = [x[0] for x in results]
    times = [x[1] for x in results]
    S.check("conc.50_reads_status", all(s == 200 for s in statuses),
            f"statuses={statuses}")
    S.check("conc.50_reads_latency", max(times) <= 1.0,
            f"max={max(times):.3f}s total={total:.3f}s")
    S.note(f"50 concurrent GET /summary: max {max(times):.3f}s total {total:.3f}s")

    # 50 concurrent distinct releases -> all accepted and persisted
    must_reset(S, c)
    versions = [f"1.0.{i}" for i in range(50)]

    def one_release(v):
        cl = Client(c.base_url)
        try:
            r, el, err = release(cl, "libz", v, day=0, token=FEED)
            return r.status_code if r is not None else err, el
        finally:
            cl.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=50) as ex:
        results = list(ex.map(one_release, versions))
    S.check("conc.50_releases_all_201",
            all(x[0] == 201 for x in results), f"got {[x[0] for x in results]}")
    S.check("conc.50_releases_latency",
            all(x[1] <= 1.0 for x in results),
            f"max={max(x[1] for x in results):.3f}s")
    persisted = True
    persist_detail = ""
    for v in sorted(versions):
        r, el, err = scan(c, "d1", [{"package": "libz", "version": v}], day=0)
        if r is None or r.status_code != 200:
            persisted = False
            persist_detail = f"{v}: {r.status_code if r is not None else err}"
            break
    S.check("conc.50_releases_persisted", persisted, persist_detail)

    # 50 concurrent scans on 50 deployments -> accurate summary
    b = {
        "teams": [{"team_id": "t1", "token": T1}],
        "deployments": [
            {"deployment_id": f"d{i:02}", "team_id": "t1", "criticality": 3,
             "windows": list(range(7))} for i in range(50)
        ],
        "feed_token": FEED, "scanner_token": SCANNER, "ops_token": OPS,
    }
    must_reset(S, c, b)
    release(c, "libz", "1.0.0", day=0)
    advise(c, "A1", package="libz", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}],
           severity=50, day=0)

    def one_scan(did):
        cl = Client(c.base_url)
        try:
            r, el, err = scan(cl, did, [{"package": "libz", "version": "1.0.0"}], day=0)
            return r.status_code if r is not None else err, el
        finally:
            cl.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=50) as ex:
        results = list(ex.map(one_scan, [f"d{i:02}" for i in range(50)]))
    S.check("conc.50_scans_all_200",
            all(x[0] == 200 for x in results), f"got {[x[0] for x in results]}")
    r, el, err = c.get("/summary", token=OPS)
    body = S.ok_json("conc.50_scans_summary", r, el, err, 200)
    S.check("conc.50_scans_exposures50",
            (body or {}).get("open_exposures") == 50 and (body or {}).get("risk") == 50 * 3 * 50,
            f"got {body}")

    # concurrent identical idempotent retries return identical first response
    must_reset(S, c)
    k = key()

    def one_plan(_):
        cl = Client(c.base_url)
        try:
            r, el, err = plan(cl, day=3, slots=1, k=k)
            return (r.status_code, r.text) if r is not None else (err, "")
        finally:
            cl.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
        results = list(ex.map(one_plan, range(20)))
    S.check("conc.idem_same_key_all_201",
            all(s == 201 for s, _ in results), f"got {[s for s, _ in results]}")
    bodies = {t for _, t in results}
    S.check("conc.idem_same_key_same_body", len(bodies) == 1,
            f"got {len(bodies)} distinct bodies")
    r, el, err = plan(c, day=4, slots=1, k=key())
    S.req("conc.idem_only_one_plan_other_day_ok", r, el, err, 201)

    # concurrent plans same day different keys -> one 201 rest 409 already_planned
    must_reset(S, c)

    def one_plan2(_):
        cl = Client(c.base_url)
        try:
            r, el, err = plan(cl, day=2, slots=1, k=key())
            return r.status_code if r is not None else err
        finally:
            cl.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
        results = list(ex.map(one_plan2, range(20)))
    S.check("conc.same_day_one_201",
            results.count(201) == 1 and results.count(409) == 19,
            f"got {results}")

    # request-time limit on every operation in a modest fleet
    b = {
        "teams": [{"team_id": f"t{i:02}", "token": f"tt-{i:02}"} for i in range(10)],
        "deployments": [
            {"deployment_id": f"d{i:03}", "team_id": f"t{i % 10:02}", "criticality": 3,
             "windows": list(range(7))} for i in range(150)
        ],
        "feed_token": FEED, "scanner_token": SCANNER, "ops_token": OPS,
    }
    r, el, err = reset(c, b)
    S.req("scale.reset_204", r, el, err, 204)
    S.check("scale.reset_latency", el <= 10.0, f"{el:.3f}s")
    # 30 packages x 5 releases = 150 releases
    for pi in range(30):
        for vi in range(5):
            r, el, err = release(c, f"pkg{pi:02}", f"1.{vi}.0", day=0)
            if r is None or r.status_code != 201:
                S.check("scale.release_setup", False, f"{r.status_code if r else err} {err}")
                break
            if el > 1.0:
                S.check("scale.release_latency", False, f"{el:.3f}s")
                break
    for ai in range(60):
        advice_pkg = f"pkg{ai % 30:02}"
        r, el, err = advise(c, aid=f"SA{ai:03}", package=advice_pkg,
                            ranges=[{"introduced": "1.0.0", "fixed": "1.4.0"}],
                            severity=50 + (ai % 40), day=0)
        if r is None or r.status_code != 201:
            S.check("scale.advisory_setup", False,
                    f"{r.status_code if r else err} {err} {r.text[:100] if r else ''}")
            break
    S.note("scale: releases/advisories setup complete")
    for di in range(150):
        pkgs = [{"package": f"pkg{(di + j) % 30:02}", "version": "1.0.0"} for j in range(10)]
        r, el, err = scan(c, f"d{di:03}", pkgs, day=0)
        if r is None or r.status_code != 200:
            S.check("scale.scan_setup", False,
                    f"{r.status_code if r else err} {err} {r.text[:100] if r else ''}")
            break
    for name, method, path, token, body in [
        ("exposures", "GET", "/exposures?limit=500", OPS, MISSING),
        ("summary", "GET", "/summary", OPS, MISSING),
        ("plan", "POST", "/plans", OPS, {"day": 1, "slots": 36}),
    ]:
        kw = {"token": token}
        if method == "POST":
            kw["body"] = body
            kw["key"] = key()
        r, el, err = c.request(method, path, **kw)
        if r is None:
            S.check("scale." + name, False, f"transport {err} ({el:.3f}s)")
        else:
            S.check("scale." + name, r.status_code in (200, 201),
                    f"status={r.status_code} {r.text[:200]}")
            S.check("scale." + name + "_latency", el <= 1.0, f"{el:.3f}s")
            S.note(f"scale {name}: {r.status_code} in {el:.3f}s")
    r, el, err = c.get("/_test/export", token=None, timeout=10.0)
    S.req("scale.export_200", r, el, err, 200)
    S.check("scale.export_latency", el <= 10.0, f"{el:.3f}s")
    doc = r.json() if r is not None and r.status_code == 200 else None
    if doc is not None:
        r, el, err = c.post("/_test/import", token=None, body=doc, key=None, timeout=10.0)
        S.req("scale.import_204", r, el, err, 204)
        S.check("scale.import_latency", el <= 10.0, f"{el:.3f}s")


def restart_checks(S, c, container, base_url):
    """Populate distinctive state, SIGKILL the container, restart same container, verify."""
    must_reset(S, c)
    release(c, "libz", "1.0.0", day=0)
    release(c, "libz", "1.2.0", day=0)
    advise(c, "A1", package="libz", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}],
           severity=75, day=0)
    scan(c, "d1", [{"package": "libz", "version": "1.0.0"}], day=2)
    k = key()
    r, el, err = advise(c, aid="PERSIST", package="libq",
                        ranges=[{"introduced": None, "fixed": "1.0.0"}], day=3, k=k)
    resp = S.ok_json("restart.setup_advisory", r, el, err, 201)
    r, el, err = plan(c, day=4, slots=2)
    plan_resp = S.ok_json("restart.setup_plan", r, el, err, 201)
    c.close()

    proc = subprocess.run(["docker", "kill", container], capture_output=True, text=True)
    S.check("restart.kill", proc.returncode == 0, f"stderr={proc.stderr}")
    t0 = time.perf_counter()
    proc = subprocess.run(["docker", "start", container], capture_output=True, text=True)
    S.check("restart.start", proc.returncode == 0, f"stderr={proc.stderr}")
    try:
        dd.wait_healthy(base_url, timeout=60.0, container=container)
        S.check("restart.healthy_within_60s", True)
        S.note(f"restart healthy in {time.perf_counter() - t0:.3f}s")
    except Exception as exc:  # noqa: BLE001
        S.check("restart.healthy_within_60s", False, f"{exc}")
        return

    c2 = Client(base_url)
    try:
        r, el, err = c2.get("/summary", token=OPS)
        body = S.ok_json("restart.summary", r, el, err, 200)
        S.check("restart.summary_state",
                (body or {}).get("day") == 4 and (body or {}).get("open_exposures") == 1,
                f"got {body}")
        r, el, err = c2.get("/advisories/PERSIST", token=OPS)
        S.req("restart.advisory_persisted", r, el, err, 200)
        r, el, err = c2.get("/exposures", token=OPS)
        body = S.ok_json("restart.exposures", r, el, err, 200)
        exps = (body or {}).get("exposures", [])
        S.check("restart.exposure_persisted",
                len(exps) == 1 and exps[0].get("opened_day") == 2
                and exps[0].get("fix_by") == 32, f"got {body}")
        r, el, err = advise(c2, aid="PERSIST", package="libq",
                            ranges=[{"introduced": None, "fixed": "1.0.0"}], day=3, k=k)
        replay = S.ok_json("restart.idempotency_replay", r, el, err, 201)
        S.check("restart.idempotency_same", replay == resp, f"{resp} vs {replay}")
        r, el, err = release(c2, "libz", "1.2.0", day=3)
        S.err("restart.stale_time_persisted", r, el, err, 409, "stale_time")
        r, el, err = plan(c2, day=4, slots=2, k=key())
        S.err("restart.already_planned_persisted", r, el, err, 409, "already_planned")
        r, el, err = c2.get("/summary", token=OPS)
        S.req("restart.summary_still_there", r, el, err, 200)
    finally:
        c2.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="/workspace/dark-factory-work/exposure-submission/stage-1")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--skip-restart", action="store_true")
    ap.add_argument("--output", default=None)
    args = ap.parse_args()

    repo = pathlib.Path(args.repo)
    S = Suite()
    image = None
    container = None
    try:
        image = dd.build_image(str(repo))
        container, base_url, _ = dd.start_service(image, mode=dd.HOST)
        t0 = time.perf_counter()
        dd.wait_healthy(base_url, timeout=60.0, container=container)
        S.check("boot.healthy_within_60s", True)
        S.note(f"boot healthy in {time.perf_counter() - t0:.3f}s")

        c = Client(base_url)
        try:
            for fn in (section_reset, section_auth, section_order,
                       section_names_versions_days, section_tokens,
                       section_releases_advisories, section_deployments,
                       section_exposures, section_plans, section_summary,
                       section_idempotency, section_state_transfer,
                       section_concurrency):
                S.note("=== " + fn.__name__ + " ===")
                fn(S, c)
            if not args.skip_restart:
                S.note("=== restart_checks ===")
                restart_checks(S, c, container, base_url)
        finally:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        S.check("audit.crash", False, f"{type(exc).__name__}: {exc}")
    finally:
        if container and not args.keep:
            dd.stop(container)
        if image and not args.keep:
            dd.remove_image(image)

    out = "\n".join(S.lines) + f"\n\n{S.passed}/{S.passed + S.failed} checks passed; {S.failed} failed\n"
    if S.failures:
        out += "\nFAILURES:\n"
        for name, detail in S.failures:
            out += f"- {name}: {detail}\n"
    if args.output:
        pathlib.Path(args.output).write_text(out)
    print(out)
    return 0 if S.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
