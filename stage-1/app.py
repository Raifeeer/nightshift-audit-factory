"""Exposure — stage 1 service.

Tracks which software each deployment runs, which published advisories it is
exposed to, and which upgrades to make each day. Only the HTTP API is required.

Storage: the core state lives in `state.json` (rewritten atomically on every
mutation) and the idempotency ledger lives in `idempotency.jsonl` (append-only).
Both sit in the container's writable layer, so they survive a restart including
SIGKILL. Every mutation is persisted before its response is sent.
"""
from __future__ import annotations

import hashlib
import functools
import json
import os
import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

STATE_PATH = os.environ.get("STATE_PATH", "/app/state.json")
IDEM_PATH = os.environ.get("IDEM_PATH", "/app/idempotency.jsonl")

VERSION_RE = re.compile(r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})")
PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")

BANDS = ((90, 7), (70, 30), (40, 90), (0, 180))

LOCK = threading.RLock()


def fresh_state() -> dict:
    return {
        "accepted_day": 0,
        "teams": [],
        "tokens": {},
        "callers": {},
        "tokens_ever": {},
        "deployments": {},
        "releases": {},
        "advisories": {},
        "exposures": {},
        "plans": {},
    }


STATE = fresh_state()
IDEM: dict = {}


# --- small helpers ------------------------------------------------------------------

def is_version(s) -> bool:
    return isinstance(s, str) and bool(VERSION_RE.fullmatch(s))


@functools.lru_cache(maxsize=None)
def parse_version(s):
    return tuple(int(x) for x in s.split("."))


def is_package(s) -> bool:
    return isinstance(s, str) and bool(PACKAGE_RE.fullmatch(s))


def is_id(s) -> bool:
    return isinstance(s, str) and bool(ID_RE.fullmatch(s))


def is_nonneg_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and x >= 0


def band(severity: int) -> int:
    return next(days for floor, days in BANDS if severity >= floor)


def inside(v: str, ranges) -> bool:
    vv = parse_version(v)
    for r in ranges:
        intro, fixed = r["introduced"], r["fixed"]
        if intro is not None and vv < parse_version(intro):
            continue
        if fixed is not None and vv >= parse_version(fixed):
            continue
        return True
    return False


def hash_body(body) -> str:
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def err(status, code):
    return (status, {"error": {"code": code, "message": code}})


# --- persistence --------------------------------------------------------------------

def save_state() -> None:
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(STATE, f, separators=(",", ":"))
    os.replace(tmp, STATE_PATH)


def load_state() -> None:
    global STATE
    if os.path.exists(STATE_PATH):
        with open(STATE_PATH, encoding="utf-8") as f:
            STATE = json.load(f)
    else:
        STATE = fresh_state()


def append_idem(caller, key, entry) -> None:
    with open(IDEM_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps({"caller": caller, "key": key, **entry},
                           separators=(",", ":")) + "\n")


def truncate_idem() -> None:
    with open(IDEM_PATH, "w", encoding="utf-8") as f:
        f.write("")


def rewrite_idem() -> None:
    with open(IDEM_PATH, "w", encoding="utf-8") as f:
        for caller, bucket in IDEM.items():
            for key, entry in bucket.items():
                f.write(json.dumps({"caller": caller, "key": key, **entry},
                                   separators=(",", ":")) + "\n")


def load_idem() -> None:
    global IDEM
    IDEM = {}
    if not os.path.exists(IDEM_PATH):
        return
    with open(IDEM_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                caller = obj.pop("caller")
                key = obj.pop("key")
                IDEM.setdefault(caller, {})[key] = obj
            except (ValueError, KeyError, TypeError):
                pass


# --- state-derived helpers ----------------------------------------------------------

def settings_at(dep, day):
    c = w = None
    for d0, cc, ww in dep["history"]:
        if d0 <= day:
            c, w = cc, ww
    return c, w


def deployment_json(dep):
    return {
        "deployment_id": dep["deployment_id"],
        "team_id": dep["team_id"],
        "criticality": dep["history"][-1][1],
        "windows": dep["history"][-1][2],
        "packages": [{"package": p, "version": v}
                     for p, v in sorted(dep["packages"].items())],
        "last_scan_day": dep["last_scan_day"],
    }


def add_release(pkg, ver) -> None:
    lst = STATE["releases"].setdefault(pkg, [])
    if ver not in lst:
        lst.append(ver)
        lst.sort(key=parse_version)


def oldest_closer(pkg, ver, ranges):
    vv = parse_version(ver)
    best = None
    for cand in STATE["releases"].get(pkg, []):
        if parse_version(cand) <= vv:
            continue
        if inside(cand, ranges):
            continue
        if best is None or parse_version(cand) < parse_version(best):
            best = cand
    return best


def recompute_deployment_exposures(d_id, day) -> None:
    dep = STATE["deployments"][d_id]
    running = dep["packages"]
    advs = STATE["exposures"].setdefault(d_id, {})
    for a_id in list(advs.keys()):
        adv = STATE["advisories"][a_id]
        v = running.get(adv["package"])
        if v is None or not inside(v, adv["ranges"]):
            del advs[a_id]
    for a_id, adv in STATE["advisories"].items():
        v = running.get(adv["package"])
        if v is not None and inside(v, adv["ranges"]) and a_id not in advs:
            advs[a_id] = day


def recompute_advisory_exposures(a_id, day) -> None:
    adv = STATE["advisories"][a_id]
    for d_id, dep in STATE["deployments"].items():
        v = dep["packages"].get(adv["package"])
        if v is not None and inside(v, adv["ranges"]):
            STATE["exposures"].setdefault(d_id, {})[a_id] = day


def exposure_weight(d_id, a_id, opened, day) -> int:
    dep = STATE["deployments"][d_id]
    adv = STATE["advisories"][a_id]
    c, _ = settings_at(dep, day)
    exploited = adv["exploited_day"] is not None and adv["exploited_day"] <= day
    due = opened + band(adv["severity"])
    overdue = day > due
    return c * adv["severity"] * (10 if exploited else 1) * (5 if overdue else 1)


def make_plan(day, slots):
    fallback_cache = {}
    adv_sev, adv_band, adv_expl = {}, {}, {}
    for a_id, adv in STATE["advisories"].items():
        adv_sev[a_id] = adv["severity"]
        adv_band[a_id] = band(adv["severity"])
        adv_expl[a_id] = adv["exploited_day"] is not None and adv["exploited_day"] <= day
    candidates = []
    for d_id in sorted(STATE["deployments"]):
        dep = STATE["deployments"][d_id]
        crit, win = settings_at(dep, day)
        if day % 7 not in win:
            continue
        running = dep["packages"]
        by_pkg = {}
        for a_id in STATE["exposures"].get(d_id, {}):
            pkg = STATE["advisories"][a_id]["package"]
            if pkg in running:
                by_pkg.setdefault(pkg, []).append(a_id)
        for pkg, a_ids in by_pkg.items():
            ver = running[pkg]
            vv = parse_version(ver)
            flat = [r for a_id in a_ids for r in STATE["advisories"][a_id]["ranges"]]
            all_outside = None
            for cand in STATE["releases"].get(pkg, []):
                if parse_version(cand) <= vv:
                    continue
                if inside(cand, flat):
                    continue
                all_outside = cand
                break
            best_w, best_a, best_target = -1, None, None
            for a_id in a_ids:
                if all_outside is not None:
                    target = all_outside
                else:
                    fb_key = (pkg, ver, a_id)
                    if fb_key not in fallback_cache:
                        fallback_cache[fb_key] = oldest_closer(
                            pkg, ver, STATE["advisories"][a_id]["ranges"])
                    target = fallback_cache[fb_key]
                if target is None:
                    continue
                opened = STATE["exposures"][d_id][a_id]
                w = crit * adv_sev[a_id] * (10 if adv_expl[a_id] else 1) \
                    * (5 if day > opened + adv_band[a_id] else 1)
                if best_a is None or w > best_w or (w == best_w and a_id < best_a):
                    best_w, best_a, best_target = w, a_id, target
            if best_a is not None:
                candidates.append((best_w, d_id, best_a, pkg, best_target))
    candidates.sort(key=lambda x: (-x[0], x[1], x[2]))
    upgrades = []
    for w, d_id, a_id, pkg, target in candidates:
        if len(upgrades) >= slots:
            break
        upgrades.append({"deployment_id": d_id, "package": pkg, "version": target})
    return {"day": day, "slots": slots, "upgrades": upgrades}


def open_exposure_rows(caller):
    rows = []
    for d_id in sorted(STATE["deployments"]):
        dep = STATE["deployments"][d_id]
        if caller.startswith("team:") and caller != "team:" + dep["team_id"]:
            continue
        for a_id in sorted(STATE["exposures"].get(d_id, {})):
            adv = STATE["advisories"][a_id]
            opened = STATE["exposures"][d_id][a_id]
            ver = dep["packages"].get(adv["package"])
            if ver is None:
                continue
            due = opened + band(adv["severity"])
            rows.append({
                "deployment_id": d_id,
                "advisory_id": a_id,
                "package": adv["package"],
                "version": ver,
                "opened_day": opened,
                "fix_by": due,
                "exploited": adv["exploited_day"] is not None,
                "overdue": STATE["accepted_day"] > due,
            })
    return rows


# --- request handler ----------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "exposure/1"

    def log_message(self, *args):
        pass

    # -- plumbing --
    def send_json(self, status, payload) -> None:
        body = b"" if payload is None else json.dumps(payload, separators=(",", ":")).encode()
        self.send_response(status)
        if body:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def fail(self, status, code) -> None:
        self.send_json(status, {"error": {"code": code, "message": code}})

    def read_body(self):
        length = self.headers.get("Content-Length") or "0"
        try:
            length = int(length)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return data if isinstance(data, dict) else None

    def drain(self):
        self._body = self.read_body()

    def bearer_token(self):
        auth = self.headers.get("Authorization")
        if not auth or not auth.startswith("Bearer "):
            return None
        token = auth[7:].strip()
        return token or None

    def get_caller(self):
        token = self.bearer_token()
        if token is None or token not in STATE["tokens"]:
            self.fail(401, "unauthenticated")
            return None
        return STATE["tokens"][token]

    def qparam(self, name):
        vals = getattr(self, "_query", {}).get(name)
        return vals[0] if vals else None

    def idempotent(self, caller, path, body, fn) -> None:
        key = self.headers.get("Idempotency-Key")
        if key is None or not (1 <= len(key) <= 200):
            self.fail(422, "validation_failed")
            return
        bucket = IDEM.setdefault(caller, {})
        body_hash = hash_body(body)
        entry = bucket.get(key)
        if entry is not None:
            if entry["path"] == path and entry["body"] == body_hash:
                self.send_json(entry["status"], entry["response"])
                return
            self.fail(409, "idempotency_key_reuse")
            return
        status, response = fn()
        bucket[key] = {"path": path, "body": body_hash,
                       "status": status, "response": response}
        append_idem(caller, key, bucket[key])
        save_state()
        self.send_json(status, response)

    # -- routing --
    def do_GET(self):
        with LOCK:
            self.route_get()

    def do_POST(self):
        with LOCK:
            self.drain()
            self.route_post()

    def route_get(self):
        parsed = urlparse(self.path)
        self._query = parse_qs(parsed.query, keep_blank_values=True)
        segs = [s for s in parsed.path.split("/") if s]
        head = segs[0] if segs else ""
        if head == "health" and len(segs) == 1:
            return self.send_json(200, {"status": "ok"})
        if head == "summary" and len(segs) == 1:
            return self.do_summary()
        if head == "exposures" and len(segs) == 1:
            return self.do_exposures()
        if head == "deployments" and len(segs) == 2:
            return self.do_get_deployment(segs[1])
        if head == "advisories" and len(segs) == 2:
            return self.do_get_advisory(segs[1])
        if head == "_test" and len(segs) == 2 and segs[1] == "export":
            return self.do_export()
        self.fail(404, "not_found")

    def route_post(self):
        parsed = urlparse(self.path)
        self._query = parse_qs(parsed.query, keep_blank_values=True)
        segs = [s for s in parsed.path.split("/") if s]
        head = segs[0] if segs else ""
        if head == "_test":
            if len(segs) == 2 and segs[1] == "reset":
                return self.do_reset()
            if len(segs) == 2 and segs[1] == "import":
                return self.do_import()
            return self.fail(404, "not_found")
        if head == "releases" and len(segs) == 1:
            return self.do_release()
        if head == "advisories" and len(segs) == 1:
            return self.do_advisory()
        if head == "advisories" and len(segs) == 3 and segs[2] == "exploited":
            return self.do_exploited(segs[1])
        if head == "deployments" and len(segs) == 3 and segs[2] == "scans":
            return self.do_scan(segs[1])
        if head == "deployments" and len(segs) == 3 and segs[2] == "changes":
            return self.do_change(segs[1])
        if head == "tokens" and len(segs) == 1:
            return self.do_token()
        if head == "plans" and len(segs) == 1:
            return self.do_plan()
        self.fail(404, "not_found")

    # -- GET endpoints --
    def do_summary(self):
        caller = self.get_caller()
        if caller is None:
            return
        if caller != "ops":
            return self.fail(403, "forbidden")
        day = STATE["accepted_day"]
        open_count = overdue = exploited_open = risk = 0
        for d_id, advs in STATE["exposures"].items():
            for a_id, opened in advs.items():
                adv = STATE["advisories"][a_id]
                open_count += 1
                due = opened + band(adv["severity"])
                if day > due:
                    overdue += 1
                if adv["exploited_day"] is not None:
                    exploited_open += 1
                risk += exposure_weight(d_id, a_id, opened, day)
        self.send_json(200, {"day": day, "open_exposures": open_count,
                             "overdue": overdue, "exploited_open": exploited_open,
                             "risk": risk})

    def do_exposures(self):
        caller = self.get_caller()
        if caller is None:
            return
        if caller in ("feed", "scanner"):
            return self.fail(403, "forbidden")
        dep_filter = self.qparam("deployment_id")
        if dep_filter is not None:
            dep = STATE["deployments"].get(dep_filter)
            if dep is None:
                return self.fail(404, "not_found")
            if caller.startswith("team:") and caller != "team:" + dep["team_id"]:
                return self.fail(404, "not_found")
        limit_raw = self.qparam("limit")
        if limit_raw is None:
            limit = 100
        else:
            try:
                limit = int(limit_raw)
            except (ValueError, TypeError):
                return self.fail(422, "validation_failed")
            if not (1 <= limit <= 500):
                return self.fail(422, "validation_failed")
        after_raw = self.qparam("after")
        after_key = None
        if after_raw is not None:
            parts = after_raw.split("/")
            if len(parts) != 2 or not is_id(parts[0]) or not is_id(parts[1]):
                return self.fail(422, "validation_failed")
            after_key = (parts[0], parts[1])
        rows = open_exposure_rows(caller)
        if dep_filter is not None:
            rows = [r for r in rows if r["deployment_id"] == dep_filter]
        if after_key is not None:
            rows = [r for r in rows
                    if (r["deployment_id"], r["advisory_id"]) > after_key]
        has_more = len(rows) > limit
        self.send_json(200, {"exposures": rows[:limit], "has_more": has_more})

    def do_get_deployment(self, did):
        caller = self.get_caller()
        if caller is None:
            return
        if caller in ("feed", "scanner"):
            return self.fail(403, "forbidden")
        dep = STATE["deployments"].get(did)
        if dep is None:
            return self.fail(404, "not_found")
        if caller.startswith("team:") and caller != "team:" + dep["team_id"]:
            return self.fail(404, "not_found")
        self.send_json(200, {"deployment": deployment_json(dep)})

    def do_get_advisory(self, aid):
        caller = self.get_caller()
        if caller is None:
            return
        if caller != "ops":
            return self.fail(403, "forbidden")
        adv = STATE["advisories"].get(aid)
        if adv is None:
            return self.fail(404, "not_found")
        self.send_json(200, {"advisory": adv})

    def do_export(self):
        self.send_json(200, {"format": "exposure-stage-1", "version": 1,
                             "state": STATE, "idempotency": IDEM})

    # -- POST endpoints --
    def do_reset(self):
        body = self._body
        if body is None or not self.valid_reset_body(body):
            return self.fail(422, "validation_failed")
        self.apply_reset(body)
        self.send_json(204, None)

    def do_import(self):
        body = self._body
        if body is None or not isinstance(body, dict):
            return self.fail(422, "validation_failed")
        if body.get("format") != "exposure-stage-1" or body.get("version") != 1:
            return self.fail(422, "validation_failed")
        st = body.get("state")
        idem = body.get("idempotency")
        if not isinstance(st, dict) or not isinstance(idem, dict):
            return self.fail(422, "validation_failed")
        if not self.valid_state_shape(st) or not self.valid_idem_shape(idem):
            return self.fail(422, "validation_failed")
        STATE.clear()
        STATE.update(st)
        IDEM.clear()
        IDEM.update(idem)
        save_state()
        rewrite_idem()
        self.send_json(204, None)

    def do_release(self):
        caller = self.get_caller()
        if caller is None:
            return
        if caller != "feed":
            return self.fail(403, "forbidden")
        body = self._body
        if body is None or not self.valid_release_body(body):
            return self.fail(422, "validation_failed")
        self.idempotent(caller, "/releases", body, lambda: self.apply_release(body))

    def do_advisory(self):
        caller = self.get_caller()
        if caller is None:
            return
        if caller != "feed":
            return self.fail(403, "forbidden")
        body = self._body
        if body is None or not self.valid_advisory_body(body):
            return self.fail(422, "validation_failed")
        self.idempotent(caller, "/advisories", body, lambda: self.apply_advisory(body))

    def do_exploited(self, aid):
        caller = self.get_caller()
        if caller is None:
            return
        if caller != "feed":
            return self.fail(403, "forbidden")
        if aid not in STATE["advisories"]:
            return self.fail(404, "not_found")
        body = self._body
        if body is None or not self.valid_day_body(body):
            return self.fail(422, "validation_failed")
        path = "/advisories/%s/exploited" % aid
        self.idempotent(caller, path, body, lambda: self.apply_exploited(aid, body))

    def do_scan(self, did):
        caller = self.get_caller()
        if caller is None:
            return
        if caller != "scanner":
            return self.fail(403, "forbidden")
        if did not in STATE["deployments"]:
            return self.fail(404, "not_found")
        body = self._body
        if body is None or not self.valid_scan_body(body):
            return self.fail(422, "validation_failed")
        path = "/deployments/%s/scans" % did
        self.idempotent(caller, path, body, lambda: self.apply_scan(did, body))

    def do_change(self, did):
        caller = self.get_caller()
        if caller is None:
            return
        if caller != "ops":
            return self.fail(403, "forbidden")
        if did not in STATE["deployments"]:
            return self.fail(404, "not_found")
        body = self._body
        if body is None or not self.valid_change_body(body):
            return self.fail(422, "validation_failed")
        path = "/deployments/%s/changes" % did
        self.idempotent(caller, path, body, lambda: self.apply_change(did, body))

    def do_token(self):
        caller = self.get_caller()
        if caller is None:
            return
        if caller != "ops":
            return self.fail(403, "forbidden")
        body = self._body
        if body is None or not self.valid_token_body(body):
            return self.fail(422, "validation_failed")
        self.idempotent(caller, "/tokens", body, lambda: self.apply_token(body))

    def do_plan(self):
        caller = self.get_caller()
        if caller is None:
            return
        if caller != "ops":
            return self.fail(403, "forbidden")
        body = self._body
        if body is None or not self.valid_plan_body(body):
            return self.fail(422, "validation_failed")
        self.idempotent(caller, "/plans", body, lambda: self.apply_plan(body))

    # -- validation --
    def valid_day_body(self, body):
        for k in body:
            if k != "day":
                return False
        return is_nonneg_int(body.get("day"))

    def valid_release_body(self, body):
        for k in body:
            if k not in ("package", "version", "day"):
                return False
        return (is_package(body.get("package"))
                and is_version(body.get("version"))
                and is_nonneg_int(body.get("day")))

    def valid_advisory_body(self, body):
        for k in body:
            if k not in ("advisory_id", "package", "ranges", "severity",
                         "likelihood", "day"):
                return False
        if not is_id(body.get("advisory_id")) or not is_package(body.get("package")):
            return False
        ranges = body.get("ranges")
        if not isinstance(ranges, list) or not (1 <= len(ranges) <= 10):
            return False
        for r in ranges:
            if not isinstance(r, dict):
                return False
            for k in r:
                if k not in ("introduced", "fixed"):
                    return False
            if "introduced" not in r or "fixed" not in r:
                return False
            intro, fixed = r["introduced"], r["fixed"]
            if intro is not None and not is_version(intro):
                return False
            if fixed is not None and not is_version(fixed):
                return False
            if intro is not None and fixed is not None and \
                    parse_version(intro) >= parse_version(fixed):
                return False
        sev, lik = body.get("severity"), body.get("likelihood")
        if not (isinstance(sev, int) and not isinstance(sev, bool) and 0 <= sev <= 100):
            return False
        if not (isinstance(lik, int) and not isinstance(lik, bool) and 0 <= lik <= 1000):
            return False
        return is_nonneg_int(body.get("day"))

    def valid_scan_body(self, body):
        for k in body:
            if k not in ("day", "packages"):
                return False
        if not is_nonneg_int(body.get("day")):
            return False
        packages = body.get("packages")
        if not isinstance(packages, list):
            return False
        seen = set()
        for p in packages:
            if not isinstance(p, dict):
                return False
            for k in p:
                if k not in ("package", "version"):
                    return False
            pkg, ver = p.get("package"), p.get("version")
            if not is_package(pkg) or not is_version(ver):
                return False
            if pkg in seen:
                return False
            seen.add(pkg)
        return True

    def valid_change_body(self, body):
        for k in body:
            if k not in ("day", "criticality", "windows"):
                return False
        if not is_nonneg_int(body.get("day")):
            return False
        has_crit, has_win = "criticality" in body, "windows" in body
        if not has_crit and not has_win:
            return False
        if has_crit:
            crit = body["criticality"]
            if not (isinstance(crit, int) and not isinstance(crit, bool)
                    and 1 <= crit <= 5):
                return False
        if has_win:
            win = body["windows"]
            if not isinstance(win, list) or not win:
                return False
            if not all(isinstance(x, int) and not isinstance(x, bool)
                       and 0 <= x <= 6 for x in win):
                return False
            if len(set(win)) != len(win):
                return False
        return True

    def valid_token_body(self, body):
        for k in body:
            if k not in ("role", "team_id", "token", "day"):
                return False
        token, day = body.get("token"), body.get("day")
        if not isinstance(token, str) or not token:
            return False
        if not is_nonneg_int(day):
            return False
        has_role, has_team = "role" in body, "team_id" in body
        if has_role == has_team:
            return False
        if has_role and body["role"] not in ("feed", "scanner"):
            return False
        if has_team and not is_id(body["team_id"]):
            return False
        return True

    def valid_plan_body(self, body):
        for k in body:
            if k not in ("day", "slots"):
                return False
        slots = body.get("slots")
        return (is_nonneg_int(body.get("day"))
                and isinstance(slots, int) and not isinstance(slots, bool)
                and 0 <= slots <= 1000)

    def valid_reset_body(self, body):
        for k in body:
            if k not in ("teams", "deployments", "feed_token", "scanner_token",
                         "ops_token"):
                return False
        teams = body.get("teams")
        deployments = body.get("deployments")
        feed = body.get("feed_token")
        scanner = body.get("scanner_token")
        ops = body.get("ops_token")
        if not isinstance(teams, list) or not isinstance(deployments, list):
            return False
        if not all(isinstance(t, str) and t for t in (feed, scanner, ops)):
            return False
        team_ids, team_tokens = [], []
        for t in teams:
            if not isinstance(t, dict):
                return False
            for k in t:
                if k not in ("team_id", "token"):
                    return False
            tid, tok = t.get("team_id"), t.get("token")
            if not is_id(tid) or not isinstance(tok, str) or not tok:
                return False
            team_ids.append(tid)
            team_tokens.append(tok)
        if len(set(team_ids)) != len(team_ids):
            return False
        dep_ids = []
        for d in deployments:
            if not isinstance(d, dict):
                return False
            for k in d:
                if k not in ("deployment_id", "team_id", "criticality", "windows"):
                    return False
            did, tid = d.get("deployment_id"), d.get("team_id")
            crit, win = d.get("criticality"), d.get("windows")
            if not is_id(did) or not is_id(tid):
                return False
            if tid not in team_ids:
                return False
            if not (isinstance(crit, int) and not isinstance(crit, bool)
                    and 1 <= crit <= 5):
                return False
            if not isinstance(win, list) or not win:
                return False
            if not all(isinstance(x, int) and not isinstance(x, bool)
                       and 0 <= x <= 6 for x in win):
                return False
            if len(set(win)) != len(win):
                return False
            dep_ids.append(did)
        if len(set(dep_ids)) != len(dep_ids):
            return False
        all_tokens = [feed, scanner, ops] + team_tokens
        if len(set(all_tokens)) != len(all_tokens):
            return False
        return True

    def valid_state_shape(self, st):
        for k in ("accepted_day", "teams", "tokens", "callers", "tokens_ever",
                  "deployments", "releases", "advisories", "exposures", "plans"):
            if k not in st:
                return False
        if not isinstance(st["accepted_day"], int) or isinstance(st["accepted_day"], bool):
            return False
        if not isinstance(st["teams"], list):
            return False
        for k in ("tokens", "callers", "tokens_ever", "releases", "advisories",
                  "exposures", "plans"):
            if not isinstance(st[k], dict):
                return False
        if not isinstance(st["deployments"], dict):
            return False
        for d_id, dep in st["deployments"].items():
            if not isinstance(dep, dict) or not isinstance(dep.get("team_id"), str) \
                    or not isinstance(dep.get("packages"), dict) \
                    or not isinstance(dep.get("history"), list) or not dep["history"]:
                return False
            for entry in dep["history"]:
                if not isinstance(entry, list) or len(entry) != 3 \
                        or not isinstance(entry[0], int) \
                        or not isinstance(entry[1], int) \
                        or not isinstance(entry[2], list):
                    return False
            if dep.get("last_scan_day") is not None and \
                    not isinstance(dep["last_scan_day"], int):
                return False
        for pkg, versions in st["releases"].items():
            if not isinstance(versions, list) or \
                    not all(is_version(v) for v in versions):
                return False
        for a_id, adv in st["advisories"].items():
            if not isinstance(adv, dict) or not isinstance(adv.get("package"), str) \
                    or not isinstance(adv.get("ranges"), list) \
                    or not isinstance(adv.get("severity"), int) \
                    or not isinstance(adv.get("likelihood"), int) \
                    or not isinstance(adv.get("published_day"), int):
                return False
        for d_id, advs in st["exposures"].items():
            if not isinstance(advs, dict):
                return False
            for a_id, opened in advs.items():
                if not isinstance(opened, int):
                    return False
        for day, plan in st["plans"].items():
            if not isinstance(plan, dict) or not isinstance(plan.get("upgrades"), list):
                return False
        return True

    def valid_idem_shape(self, idem):
        if not isinstance(idem, dict):
            return False
        for caller, bucket in idem.items():
            if not isinstance(caller, str) or not isinstance(bucket, dict):
                return False
            for key, entry in bucket.items():
                if not isinstance(entry, dict) or not isinstance(entry.get("path"), str) \
                        or not isinstance(entry.get("status"), int) \
                        or not isinstance(entry.get("response"), dict):
                    return False
        return True

    # -- apply --
    def apply_reset(self, body):
        global STATE, IDEM
        teams = body["teams"]
        deployments = body["deployments"]
        feed = body["feed_token"]
        scanner = body["scanner_token"]
        ops = body["ops_token"]
        STATE = fresh_state()
        STATE["teams"] = [t["team_id"] for t in teams]
        for t in teams:
            STATE["tokens"][t["token"]] = "team:" + t["team_id"]
            STATE["callers"]["team:" + t["team_id"]] = t["token"]
        STATE["tokens"][feed] = "feed"
        STATE["callers"]["feed"] = feed
        STATE["tokens"][scanner] = "scanner"
        STATE["callers"]["scanner"] = scanner
        STATE["tokens"][ops] = "ops"
        STATE["callers"]["ops"] = ops
        STATE["tokens_ever"] = {tok: True for tok in STATE["tokens"]}
        for d in deployments:
            STATE["deployments"][d["deployment_id"]] = {
                "deployment_id": d["deployment_id"],
                "team_id": d["team_id"],
                "history": [[0, d["criticality"], d["windows"]]],
                "packages": {},
                "last_scan_day": None,
            }
        IDEM = {}
        save_state()
        truncate_idem()

    def apply_release(self, body):
        day = body["day"]
        if day < STATE["accepted_day"]:
            return err(409, "stale_time")
        pkg, ver = body["package"], body["version"]
        if ver in STATE["releases"].get(pkg, []):
            return err(409, "already_released")
        add_release(pkg, ver)
        STATE["accepted_day"] = day
        return (201, {"release": {"package": pkg, "version": ver, "day": day}})

    def apply_advisory(self, body):
        day = body["day"]
        if day < STATE["accepted_day"]:
            return err(409, "stale_time")
        aid = body["advisory_id"]
        if aid in STATE["advisories"]:
            return err(409, "already_exists")
        adv = {"advisory_id": aid, "package": body["package"],
               "ranges": body["ranges"], "severity": body["severity"],
               "likelihood": body["likelihood"], "published_day": day,
               "exploited_day": None}
        STATE["advisories"][aid] = adv
        STATE["accepted_day"] = day
        recompute_advisory_exposures(aid, day)
        return (201, {"advisory": adv})

    def apply_exploited(self, aid, body):
        day = body["day"]
        if day < STATE["accepted_day"]:
            return err(409, "stale_time")
        adv = STATE["advisories"][aid]
        if adv["exploited_day"] is not None:
            return err(409, "already_exploited")
        adv["exploited_day"] = day
        STATE["accepted_day"] = day
        return (200, {"advisory": adv})

    def apply_scan(self, did, body):
        day = body["day"]
        if day < STATE["accepted_day"]:
            return err(409, "stale_time")
        packages = body["packages"]
        for p in packages:
            if p["version"] not in STATE["releases"].get(p["package"], []):
                return err(409, "unknown_release")
        dep = STATE["deployments"][did]
        dep["packages"] = {p["package"]: p["version"] for p in packages}
        dep["last_scan_day"] = day
        STATE["accepted_day"] = day
        recompute_deployment_exposures(did, day)
        return (200, {"deployment": deployment_json(dep)})

    def apply_change(self, did, body):
        day = body["day"]
        if day < STATE["accepted_day"]:
            return err(409, "stale_time")
        dep = STATE["deployments"][did]
        last_c, last_w = dep["history"][-1][1], dep["history"][-1][2]
        new_c = body["criticality"] if "criticality" in body else last_c
        new_w = body["windows"] if "windows" in body else last_w
        dep["history"].append([day, new_c, new_w])
        STATE["accepted_day"] = day
        return (200, {"deployment": deployment_json(dep)})

    def apply_token(self, body):
        day = body["day"]
        if day < STATE["accepted_day"]:
            return err(409, "stale_time")
        token = body["token"]
        if "role" in body:
            target = body["role"]
        else:
            tid = body["team_id"]
            if tid not in STATE["teams"]:
                return err(404, "not_found")
            target = "team:" + tid
        if token in STATE["tokens_ever"]:
            return err(409, "token_taken")
        old = STATE["callers"].get(target)
        if old:
            STATE["tokens"].pop(old, None)
        STATE["tokens"][token] = target
        STATE["callers"][target] = token
        STATE["tokens_ever"][token] = True
        STATE["accepted_day"] = day
        key = "role" if "role" in body else "team_id"
        return (200, {"token": {key: body[key], "day": day}})

    def apply_plan(self, body):
        day, slots = body["day"], body["slots"]
        if day < STATE["accepted_day"]:
            return err(409, "stale_time")
        if str(day) in STATE["plans"]:
            return err(409, "already_planned")
        plan = make_plan(day, slots)
        STATE["plans"][str(day)] = {"slots": slots, "upgrades": plan["upgrades"]}
        STATE["accepted_day"] = day
        return (201, {"plan": plan})


class Server(ThreadingHTTPServer):
    request_queue_size = 256
    daemon_threads = True

    def get_request(self):
        conn, addr = super().get_request()
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return conn, addr


def main() -> None:
    load_state()
    load_idem()
    port = int(os.environ.get("PORT", "8080"))
    print(f"exposure stage-1 listening on 0.0.0.0:{port}", flush=True)
    Server(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
