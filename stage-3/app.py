"""Exposure — stage 3 service (requirements, via, reading the past).

Tracks which software each deployment runs, which published advisories it is
exposed to, and which upgrades to make each day. Only the HTTP API is required.

Storage: the core state lives in `state.json` (rewritten atomically on every
mutation) and the idempotency ledger lives in `idempotency.jsonl` (append-only).
Both sit in the container's writable layer, so they survive a restart including
SIGKILL. Every mutation is persisted before its response is sent.
"""
from __future__ import annotations

import bisect
import functools
import hashlib
import json
import os
import re
import socket
import threading
import time
import heapq
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

STATE_PATH = os.environ.get("STATE_PATH", "/app/state.json")
IDEM_PATH = os.environ.get("IDEM_PATH", "/app/idempotency.jsonl")

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
LONGEST = 64
_N = r"(?:0|[1-9][0-9]{0,8})"
_PLAIN = re.compile(rf"({_N})\.({_N})\.({_N})")
_WREN = re.compile(rf"({_N})\.({_N})\.({_N})(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
                   r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?")
_HERON = re.compile(rf"(?:({_N})!)?({_N}(?:\.{_N}){{0,4}})(?:(a|b|rc)({_N})|\.(post|dev)({_N}))?")
_CRANE = re.compile(rf"(?:({_N}):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?")
_RANK = {"dev": 0, "a": 1, "b": 2, "rc": 3, None: 4, "post": 5}
_END = ((0,), 0)
PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")

BANDS = ((90, 7), (70, 30), (40, 90), (0, 180))

LOCK = threading.RLock()


def _plain(text):
    found = _PLAIN.fullmatch(text)
    if not found:
        raise ValueError(text)
    return tuple(int(n) for n in found.groups())


def _wren(text):
    found = _WREN.fullmatch(text)
    if not found:
        raise ValueError(text)
    core = tuple(int(n) for n in found.groups()[:3])
    if found[4] is None:
        return core, 1, ()
    ids = []
    for ident in found[4].split("."):
        if ident.isdigit():
            if not re.fullmatch(_N, ident):
                raise ValueError(text)
            ids.append((1, int(ident), ""))
        else:
            ids.append((0, 0, ident))
    return core, 0, tuple(ids)


def _heron(text):
    found = _HERON.fullmatch(text)
    if not found:
        raise ValueError(text)
    epoch, release, pre, pre_n, other, other_n = found.groups()
    numbers = [int(n) for n in release.split(".")]
    while numbers and numbers[-1] == 0:
        numbers.pop()
    kind, n = (pre, pre_n) if pre else (other, other_n)
    return int(epoch or 0), tuple(numbers), _RANK[kind], int(n or 0)


def _weight(char):
    # `~` < end of a run < letters < `.` < `+`
    return {"~": -1, ".": 300, "+": 301}.get(char, ord(char))


def _part(text):
    runs = [((*map(_weight, letters), 0), int(digits or 0))
            for letters, digits in re.findall(r"([^0-9]*)([0-9]*)", text)
            if letters or digits]
    return (*runs, _END)


def _crane(text):
    found = _CRANE.fullmatch(text)
    if not found or re.search(r"[0-9]{10}", text):
        raise ValueError(text)
    epoch, upstream, revision = found.groups()
    return int(epoch or 0), _part(upstream), _part(revision or "0")


_ORDERS = {"plain": _plain, "wren": _wren, "heron": _heron, "crane": _crane}


@functools.lru_cache(maxsize=None)
def order(eco, text):
    """The sort key of a version of `eco`. Equal keys mean the same version.
    Raises ValueError when `text` is not a version of `eco`."""
    if eco not in _ORDERS or not isinstance(text, str) or not text.isascii() \
            or len(text) > LONGEST:
        raise ValueError(text)
    return _ORDERS[eco](text)


def fresh_state() -> dict:
    return {
        "accepted_day": 0,
        "teams": [],
        "tokens": {},
        "callers": {},
        "tokens_ever": {},
        "deployments": {},
        "releases": {},
        "yanks": {},
        "freezes": {},
        "advisories": {},
        "exposures": {},
        "plans": {},
        "requires": {},
        "closed": [],
        "floor": 0,
    }


STATE = fresh_state()
IDEM: dict = {}
PARSED: dict = {}
REQ_CACHE: dict = {}


def is_version(eco, s) -> bool:
    try:
        order(eco, s)
    except ValueError:
        return False
    return True


def is_package(s) -> bool:
    return isinstance(s, str) and bool(PACKAGE_RE.fullmatch(s))


def is_id(s) -> bool:
    return isinstance(s, str) and bool(ID_RE.fullmatch(s))


def is_nonneg_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and x >= 0


def band(severity: int) -> int:
    return next(days for floor, days in BANDS if severity >= floor)


def pkey(eco, package) -> str:
    return eco + "/" + package


def split_key(key):
    return key.split("/", 1)


def parsed_ranges(adv):
    """The bounds of an advisory's ranges as sort keys: [(introduced, fixed)]."""
    got = PARSED.get(adv["advisory_id"])
    if got is None:
        eco = adv["ecosystem"]
        got = [(None if r["introduced"] is None else order(eco, r["introduced"]),
                None if r["fixed"] is None else order(eco, r["fixed"]))
               for r in adv["ranges"]]
        PARSED[adv["advisory_id"]] = got
    return got


def inside_keys(vv, bounds) -> bool:
    for intro, fixed in bounds:
        if intro is not None and vv < intro:
            continue
        if fixed is not None and vv >= fixed:
            continue
        return True
    return False


def inside(v: str, adv) -> bool:
    return inside_keys(order(adv["ecosystem"], v), parsed_ranges(adv))


def is_yanked(key, text) -> bool:
    eco = key.split("/", 1)[0]
    vk = order(eco, text)
    return any(order(eco, y) == vk for y in STATE["yanks"].get(key, ()))


def is_frozen(d_id, day) -> bool:
    return any(a <= day <= b for a, b in STATE["freezes"].get(d_id, ()))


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


def packages_at(dep, as_of=None):
    """(packages {key: version}, last scan day) of a deployment at the end of `as_of`."""
    if as_of is None:
        return dep["packages"], dep["last_scan_day"]
    found, last = {}, -1
    for day, diff in dep["scans"]:
        if day > as_of:
            break
        for key, v in diff.items():
            if v is None:
                found.pop(key, None)
            else:
                found[key] = v
        last = day
    return found, (last if last >= 0 else None)


def deployment_json(dep, as_of=None):
    rows = []
    packages, last_scan = packages_at(dep, as_of)
    for key, v in packages.items():
        eco, name = split_key(key)
        rows.append({"ecosystem": eco, "package": name, "version": v})
    rows.sort(key=lambda r: (r["ecosystem"], r["package"]))
    if as_of is None:
        crit, win = dep["history"][-1][1], dep["history"][-1][2]
    else:
        crit, win = settings_at(dep, as_of)
    return {
        "deployment_id": dep["deployment_id"],
        "team_id": dep["team_id"],
        "criticality": crit,
        "windows": win,
        "packages": rows,
        "last_scan_day": last_scan,
    }


def release_text(key, text):
    """The text a version of `key` was released with, or None if not released."""
    eco = split_key(key)[0]
    vk = order(eco, text)
    for r in STATE["releases"].get(key, ()):
        if order(eco, r) == vk:
            return r
    return None


def add_release(key, ver, requires=()) -> None:
    eco = split_key(key)[0]
    lst = STATE["releases"].setdefault(key, [])
    lst.append(ver)
    lst.sort(key=lambda t: order(eco, t))
    if requires:
        STATE["requires"].setdefault(key, {})[ver] = requires
    REQ_CACHE.pop(key, None)


def needs(key, text):
    """What the release of `key` that `text` is the same version as requires:
    [(required package key, (introduced, fixed) as sort keys)]."""
    got = REQ_CACHE.get(key)
    if got is None:
        eco = split_key(key)[0]
        table = STATE["requires"].get(key, {})
        got = {}
        for released in STATE["releases"].get(key, ()):
            reqs = table.get(released)
            if reqs:
                got[order(eco, released)] = [
                    (pkey(eco, r["package"]),
                     (None if r["range"]["introduced"] is None
                      else order(eco, r["range"]["introduced"]),
                      None if r["range"]["fixed"] is None
                      else order(eco, r["range"]["fixed"])))
                    for r in reqs]
        REQ_CACHE[key] = got
    return got.get(order(split_key(key)[0], text), ())


def release_requires(key, text):
    return STATE["requires"].get(key, {}).get(text, [])


def via_of(packages):
    """For each package key of `packages`, the top-level packages that reach it, as names."""
    edges, required = {}, set()
    for key, v in packages.items():
        outs = [d for d, _ in needs(key, v) if d in packages and d != key]
        edges[key] = outs
        required.update(outs)
    via = {key: set() for key in packages}
    for top in sorted(set(packages) - required):
        name = split_key(top)[1]
        seen, stack = set(), [top]
        while stack:
            key = stack.pop()
            if key not in seen:
                seen.add(key)
                via[key].add(name)
                stack.extend(edges[key])
    return {key: sorted(names) for key, names in via.items()}


def recompute_deployment_exposures(d_id, day) -> None:
    dep = STATE["deployments"][d_id]
    running = dep["packages"]
    advs = STATE["exposures"].setdefault(d_id, {})
    for a_id in list(advs.keys()):
        adv = STATE["advisories"][a_id]
        v = running.get(pkey(adv["ecosystem"], adv["package"]))
        if v is None or not inside(v, adv):
            STATE["closed"].append([d_id, a_id, advs[a_id], day])
            del advs[a_id]
    for a_id, adv in STATE["advisories"].items():
        v = running.get(pkey(adv["ecosystem"], adv["package"]))
        if v is not None and a_id not in advs and inside(v, adv):
            advs[a_id] = day


def recompute_advisory_exposures(a_id, day) -> None:
    adv = STATE["advisories"][a_id]
    key = pkey(adv["ecosystem"], adv["package"])
    for d_id, dep in STATE["deployments"].items():
        v = dep["packages"].get(key)
        if v is not None and inside(v, adv):
            STATE["exposures"].setdefault(d_id, {})[a_id] = day


PLAN_SECONDS = 0.3          # wall-clock budget of one plan search, keeps a slow host under the 1 s limit
PLAN_STATES = 60000         # most search states one plan may look at (no clock involved)
PLAN_STATS = {"truncated": 0}   # plans whose search hit that limit, for the logs


class Deployment:
    """What a plan knows about one deployment that may be upgraded today."""

    def __init__(self, d_id, running):
        self.d_id = d_id
        self.running = running
        self.upgrades = {}               # package key -> text it moves to
        self.version = 0                 # grows with every upgrade added
        self.dead = {}                   # search states known to lead nowhere
        self.dead_stamp = None

    def broken(self, extra):
        """The first requirement left broken once `extra` is added to the plan's upgrades
        of this deployment, as (holder, required, bounds), or None (rule 3)."""
        final = dict(self.running)
        final.update(self.upgrades)
        final.update(extra)
        for key, v in final.items():
            moved_key = key in self.upgrades or key in extra
            eco = key.split("/", 1)[0]
            for dep, bounds in needs(key, v):
                if not (moved_key or dep in self.upgrades or dep in extra):
                    continue
                there = final.get(dep)
                if there is None or not inside_keys(order(eco, there), [bounds]):
                    return key, dep, bounds
        return None


def make_plan(day, slots):
    """The starting policy: walk the open exposures by weight and add the oldest release
    that closes each and that rule 3 allows; when nothing more can be added that way, add
    the smallest set of upgrades of one deployment that closes the first exposure it can."""
    looked = [0]
    started = time.monotonic()
    avail = {}

    def releases_of(key):
        got = avail.get(key)
        if got is None:
            eco = split_key(key)[0]
            gone = {order(eco, y) for y in STATE["yanks"].get(key, ())}
            pairs = [(order(eco, t), t) for t in STATE["releases"].get(key, ())]
            pairs = [p for p in pairs if p[0] not in gone]
            got = ([p[0] for p in pairs], [p[1] for p in pairs])
            avail[key] = got
        return got

    deps = {}
    entries = []
    pair_advs = {}
    for d_id in sorted(STATE["deployments"]):
        dep = STATE["deployments"][d_id]
        crit, win = settings_at(dep, day)
        if day % 7 not in win or is_frozen(d_id, day):
            continue
        for a_id, opened in STATE["exposures"].get(d_id, {}).items():
            adv = STATE["advisories"][a_id]
            key = pkey(adv["ecosystem"], adv["package"])
            if key not in dep["packages"]:
                continue
            exploited = adv["exploited_day"] is not None and adv["exploited_day"] <= day
            w = crit * adv["severity"] * (10 if exploited else 1) \
                * (5 if day > opened + band(adv["severity"]) else 1)
            entries.append((-w, d_id, a_id, key))
            pair_advs.setdefault((d_id, key), []).append(a_id)
            if d_id not in deps:
                deps[d_id] = Deployment(d_id, dep["packages"])
    entries.sort()
    count = len(entries)
    by_dep, by_key = {}, {}
    for i, (_, d_id, _, key) in enumerate(entries):
        by_dep.setdefault(d_id, []).append(i)
        by_key.setdefault(key, []).append(i)

    plan = {"taken": 0, "stamp": 0}
    slot_set = set()                      # (package key, sort key) of shared slots
    upgrades = []

    def marginal(key, vk):
        """The slots an upgrade of `key` to `vk` adds to the plan."""
        return 0 if (key, vk) in slot_set else 1

    def add(d_id, key, vk, text):
        ctx = deps[d_id]
        eco, name = split_key(key)
        ctx.upgrades[key] = text
        ctx.version += 1
        if eco == "plain":
            plan["taken"] += 1
        elif (key, vk) not in slot_set:
            slot_set.add((key, vk))
            plan["taken"] += 1
            plan["stamp"] += 1
            mark(by_key.get(key, ()))
        upgrades.append({"deployment_id": d_id, "ecosystem": eco, "package": name,
                         "version": text})
        mark(by_dep[d_id])

    # -- phase 1: one upgrade at a time --
    pos = [0]
    dirty, in_dirty = [], set()

    def mark(indexes):
        for i in indexes:
            if i < pos[0] and i not in in_dirty:
                in_dirty.add(i)
                heapq.heappush(dirty, i)

    def single(i):
        _, d_id, a_id, key = entries[i]
        ctx = deps[d_id]
        if key in ctx.upgrades:
            return None
        eco = key.split("/", 1)[0]
        keys, texts = releases_of(key)
        start = bisect.bisect_right(keys, order(eco, ctx.running[key]))
        remaining = slots - plan["taken"]
        own = parsed_ranges(STATE["advisories"][a_id])
        everything = [parsed_ranges(STATE["advisories"][x]) for x in pair_advs[(d_id, key)]]
        passes = [everything, [own]] if len(everything) > 1 else [[own]]
        for bounds in passes:
            for j in range(start, len(keys)):
                vk = keys[j]
                if any(inside_keys(vk, b) for b in bounds):
                    continue
                if marginal(key, vk) > remaining:
                    continue
                if ctx.broken({key: texts[j]}) is not None:
                    continue
                return vk, texts[j]
        return None

    def walk():
        """Add single upgrades until none is allowed."""
        while True:
            if dirty:
                i = heapq.heappop(dirty)
                in_dirty.discard(i)
            elif pos[0] < count:
                i = pos[0]
                pos[0] += 1
            else:
                return True
            got = single(i)
            if got is not None:
                _, d_id, _, key = entries[i]
                add(d_id, key, got[0], got[1])

    # -- phase 2: a set of upgrades of one deployment --
    failed = {}                           # exposure index -> (version, stamp, remaining)

    def search(i):
        """The smallest set of upgrades of the exposure's deployment that closes it,
        as {package key: release index}, or None."""
        _, d_id, a_id, key = entries[i]
        ctx = deps[d_id]
        if key in ctx.upgrades:
            return None
        remaining = slots - plan["taken"]
        stamp = (ctx.version, plan["stamp"])
        seen_failure = failed.get(i)
        if seen_failure and seen_failure[:2] == stamp and remaining <= seen_failure[2]:
            return None
        if ctx.dead_stamp != stamp:
            ctx.dead, ctx.dead_stamp = {}, stamp
        eco = key.split("/", 1)[0]
        keys, _ = releases_of(key)
        start = bisect.bisect_right(keys, order(eco, ctx.running[key]))
        own = parsed_ranges(STATE["advisories"][a_id])
        level = [{key: j} for j in range(start, len(keys)) if not inside_keys(keys[j], own)]
        seen = set()

        def extra_cost(chosen):
            total = 0
            for k, j in chosen.items():
                total += marginal(k, releases_of(k)[0][j])
            return total

        def newer(k):
            if k in ctx.upgrades or k not in ctx.running:
                return range(0)
            ks, _t = releases_of(k)
            return range(bisect.bisect_right(ks, order(k.split("/", 1)[0],
                                                       ctx.running[k])), len(ks))

        while level:
            following = []
            for chosen in level:
                state = frozenset(chosen.items())
                if state in seen:
                    continue
                seen.add(state)
                if ctx.dead.get(state, -1) >= remaining:
                    continue
                looked[0] += 1
                if looked[0] > PLAN_STATES or (looked[0] % 64 == 0
                        and time.monotonic() - started > PLAN_SECONDS):
                    if not plan.get("cut"):
                        plan["cut"] = True
                        PLAN_STATS["truncated"] += 1
                        print("plan search truncated on day", day, flush=True)
                    return None
                if extra_cost(chosen) > remaining:
                    continue
                trial = {k: releases_of(k)[1][j] for k, j in chosen.items()}
                problem = ctx.broken(trial)
                if problem is None:
                    return chosen
                holder, dep, bounds = problem
                if dep not in chosen:
                    dep_keys, _t = releases_of(dep)
                    for j in newer(dep):
                        if inside_keys(dep_keys[j], [bounds]):
                            following.append({**chosen, dep: j})
                if holder not in chosen:
                    for j in newer(holder):
                        following.append({**chosen, holder: j})
            level = following
        for state in seen:
            if ctx.dead.get(state, -1) < remaining:
                ctx.dead[state] = remaining
        failed[i] = (*stamp, remaining)
        return None

    while True:
        if not walk() or time.monotonic() - started > PLAN_SECONDS:
            break
        found = None
        for i in range(count):
            if slots - plan["taken"] <= 0 and not slot_set:
                break
            if plan.get("cut") or time.monotonic() - started > PLAN_SECONDS:
                break
            chosen = search(i)
            if chosen is not None:
                found = (i, chosen)
                break
        if found is None:
            break
        i, chosen = found
        d_id = entries[i][1]
        for k, j in chosen.items():
            ks, ts = releases_of(k)
            add(d_id, k, ks[j], ts[j])
    return {"day": day, "slots": slots, "upgrades": upgrades}


def open_exposures(as_of=None):
    """{deployment_id: [(advisory_id, opened_day)]} of the exposures open at the end of
    `as_of`, or open now."""
    if as_of is None:
        return {d: list(advs.items()) for d, advs in STATE["exposures"].items()}
    found = {}
    for d_id, a_id, opened, closed in STATE["closed"]:
        if opened <= as_of < closed:
            found.setdefault(d_id, []).append((a_id, opened))
    for d_id, advs in STATE["exposures"].items():
        for a_id, opened in advs.items():
            if opened <= as_of:
                found.setdefault(d_id, []).append((a_id, opened))
    return found


def exposure_rows(caller, ecosystem=None, as_of=None):
    """The open exposures, as the API shows them, with the weight of each on the day."""
    day = STATE["accepted_day"] if as_of is None else as_of
    open_now = open_exposures(as_of)
    rows = []
    for d_id in sorted(open_now):
        dep = STATE["deployments"][d_id]
        if caller.startswith("team:") and caller != "team:" + dep["team_id"]:
            continue
        packages, _ = packages_at(dep, as_of)
        via = None
        crit, _w = settings_at(dep, day)
        for a_id, opened in sorted(open_now[d_id]):
            adv = STATE["advisories"][a_id]
            if ecosystem is not None and adv["ecosystem"] != ecosystem:
                continue
            key = pkey(adv["ecosystem"], adv["package"])
            ver = packages.get(key)
            if ver is None:
                continue
            if via is None:
                via = via_of(packages)
            due = opened + band(adv["severity"])
            exploited = adv["exploited_day"] is not None and adv["exploited_day"] <= day
            row = {
                "deployment_id": d_id,
                "advisory_id": a_id,
                "ecosystem": adv["ecosystem"],
                "package": adv["package"],
                "version": ver,
                "via": via[key],
                "opened_day": opened,
                "fix_by": due,
                "exploited": exploited,
                "overdue": day > due,
            }
            weight = crit * adv["severity"] * (10 if exploited else 1) \
                * (5 if day > due else 1)
            rows.append((row, weight))
    return rows


def migrate_stage_1(st):
    """A stage-1 state document, with every package put in `plain`."""
    st = json.loads(json.dumps(st))
    for dep in st["deployments"].values():
        dep["packages"] = {pkey("plain", k): v for k, v in dep["packages"].items()}
    st["releases"] = {pkey("plain", k): v for k, v in st["releases"].items()}
    for adv in st["advisories"].values():
        adv["ecosystem"] = "plain"
    st["yanks"] = {}
    st["freezes"] = {}
    return st


def migrate_stage_2(st):
    """A stage-2 state document, with releases that require nothing and no history before
    the day it was exported."""
    st = json.loads(json.dumps(st))
    st["requires"] = {}
    st["closed"] = []
    st["floor"] = st["accepted_day"]
    for dep in st["deployments"].values():
        last = dep.get("last_scan_day")
        dep["scans"] = [[-1 if last is None else last, dict(dep["packages"])]]
    return st


DASHBOARD_HTML = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "dashboard.html"), encoding="utf-8").read()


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

    def send_html(self, page) -> None:
        body = page.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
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
        if head == "dashboard" and len(segs) == 1:
            return self.send_html(DASHBOARD_HTML)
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
        if head == "yanks" and len(segs) == 1:
            return self.do_yank()
        if head == "freezes" and len(segs) == 1:
            return self.do_freeze()
        self.fail(404, "not_found")

    # -- GET endpoints --
    def read_as_of(self):
        """(ok, as_of): the `as_of` query parameter, None when absent."""
        raw = self.qparam("as_of")
        if raw is None:
            return True, None
        if not re.fullmatch(r"[0-9]{1,9}", raw):
            self.fail(422, "validation_failed")
            return False, None
        value = int(raw)
        if value > STATE["accepted_day"] or value < STATE["floor"]:
            self.fail(422, "validation_failed")
            return False, None
        return True, value

    def do_summary(self):
        caller = self.get_caller()
        if caller is None:
            return
        if caller != "ops":
            return self.fail(403, "forbidden")
        ok, as_of = self.read_as_of()
        if not ok:
            return
        day = STATE["accepted_day"] if as_of is None else as_of
        rows = exposure_rows(caller, None, as_of)
        self.send_json(200, {
            "day": day, "open_exposures": len(rows),
            "overdue": sum(1 for r, _ in rows if r["overdue"]),
            "exploited_open": sum(1 for r, _ in rows if r["exploited"]),
            "risk": sum(w for _, w in rows)})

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
        eco_filter = self.qparam("ecosystem")
        if eco_filter is not None and eco_filter not in ECOSYSTEMS:
            return self.fail(422, "validation_failed")
        after_raw = self.qparam("after")
        after_key = None
        if after_raw is not None:
            parts = after_raw.split("/")
            if len(parts) != 2 or not is_id(parts[0]) or not is_id(parts[1]):
                return self.fail(422, "validation_failed")
            after_key = (parts[0], parts[1])
        ok, as_of = self.read_as_of()
        if not ok:
            return
        rows = [r for r, _ in exposure_rows(caller, eco_filter, as_of)]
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
        ok, as_of = self.read_as_of()
        if not ok:
            return
        self.send_json(200, {"deployment": deployment_json(dep, as_of)})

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
        self.send_json(200, {"format": "exposure-stage-3", "version": 1,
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
        fmt = body.get("format")
        if fmt not in ("exposure-stage-1", "exposure-stage-2", "exposure-stage-3") \
                or body.get("version") != 1:
            return self.fail(422, "validation_failed")
        st = body.get("state")
        idem = body.get("idempotency")
        if not isinstance(st, dict) or not isinstance(idem, dict):
            return self.fail(422, "validation_failed")
        try:
            if fmt == "exposure-stage-1":
                st = migrate_stage_1(st)
            if fmt != "exposure-stage-3":
                st = migrate_stage_2(st)
            if not self.valid_state_shape(st) or not self.valid_idem_shape(idem):
                return self.fail(422, "validation_failed")
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.fail(422, "validation_failed")
        PARSED.clear()
        REQ_CACHE.clear()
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

    def do_yank(self):
        caller = self.get_caller()
        if caller is None:
            return
        if caller != "feed":
            return self.fail(403, "forbidden")
        body = self._body
        if body is None or not self.valid_yank_body(body):
            return self.fail(422, "validation_failed")
        self.idempotent(caller, "/yanks", body, lambda: self.apply_yank(body))

    def do_freeze(self):
        caller = self.get_caller()
        if caller is None:
            return
        if caller in ("feed", "scanner"):
            return self.fail(403, "forbidden")
        body = self._body
        if body is None or not self.valid_freeze_body(body):
            return self.fail(422, "validation_failed")
        self.idempotent(caller, "/freezes", body, lambda: self.apply_freeze(caller, body))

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
            if k not in ("ecosystem", "package", "version", "day", "requires"):
                return False
        eco = body.get("ecosystem", "plain")
        return (eco in ECOSYSTEMS
                and is_package(body.get("package"))
                and is_version(eco, body.get("version"))
                and is_nonneg_int(body.get("day"))
                and self.valid_requires(eco, body))

    def valid_requires(self, eco, body):
        if "requires" not in body:
            return True
        reqs = body["requires"]
        if not isinstance(reqs, list) or len(reqs) > 10:
            return False
        seen = set()
        for r in reqs:
            if not isinstance(r, dict) or set(r) != {"package", "range"}:
                return False
            name, rng = r["package"], r["range"]
            if not is_package(name) or name == body["package"] or name in seen:
                return False
            seen.add(name)
            if not isinstance(rng, dict) or set(rng) != {"introduced", "fixed"}:
                return False
            intro, fixed = rng["introduced"], rng["fixed"]
            for bound in (intro, fixed):
                if bound is not None and not is_version(eco, bound):
                    return False
            if intro is not None and fixed is not None and \
                    order(eco, intro) >= order(eco, fixed):
                return False
        return True

    def valid_yank_body(self, body):
        for k in body:
            if k not in ("ecosystem", "package", "version", "day"):
                return False
        return self.valid_release_body(body)

    def valid_freeze_body(self, body):
        for k in body:
            if k not in ("deployment_id", "from", "until", "day"):
                return False
        if not is_id(body.get("deployment_id")):
            return False
        day, start, until = body.get("day"), body.get("from"), body.get("until")
        if not (is_nonneg_int(day) and is_nonneg_int(start) and is_nonneg_int(until)):
            return False
        return start >= day and until >= start

    def valid_advisory_body(self, body):
        for k in body:
            if k not in ("advisory_id", "ecosystem", "package", "ranges", "severity",
                         "likelihood", "day"):
                return False
        eco = body.get("ecosystem", "plain")
        if eco not in ECOSYSTEMS:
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
            if intro is not None and not is_version(eco, intro):
                return False
            if fixed is not None and not is_version(eco, fixed):
                return False
            if intro is not None and fixed is not None and \
                    order(eco, intro) >= order(eco, fixed):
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
                if k not in ("ecosystem", "package", "version"):
                    return False
            eco = p.get("ecosystem", "plain")
            pkg, ver = p.get("package"), p.get("version")
            if eco not in ECOSYSTEMS or not is_package(pkg) or not is_version(eco, ver):
                return False
            if (eco, pkg) in seen:
                return False
            seen.add((eco, pkg))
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
                  "deployments", "releases", "yanks", "freezes", "advisories",
                  "exposures", "plans", "requires", "closed", "floor"):
            if k not in st:
                return False
        if not is_nonneg_int(st["floor"]) or not isinstance(st["closed"], list) \
                or not isinstance(st["requires"], dict):
            return False
        if not isinstance(st["accepted_day"], int) or isinstance(st["accepted_day"], bool):
            return False
        if not isinstance(st["teams"], list):
            return False
        for k in ("tokens", "callers", "tokens_ever", "releases", "yanks", "freezes",
                  "advisories", "exposures", "plans"):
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
            scans = dep.get("scans")
            if not isinstance(scans, list) or not all(
                    isinstance(x, list) and len(x) == 2 and isinstance(x[0], int)
                    and isinstance(x[1], dict) for x in scans):
                return False
            if dep.get("deployment_id") != d_id:
                return False
        def key_ok(key):
            if not isinstance(key, str) or "/" not in key:
                return None
            eco, name = split_key(key)
            return eco if eco in ECOSYSTEMS and is_package(name) else None

        for d_id, dep in st["deployments"].items():
            for key, v in dep["packages"].items():
                eco = key_ok(key)
                if eco is None or not is_version(eco, v):
                    return False
        for table in ("releases", "yanks"):
            for key, versions in st[table].items():
                eco = key_ok(key)
                if eco is None or not isinstance(versions, list) or \
                        not all(is_version(eco, v) for v in versions):
                    return False
        for d_id, spans in st["freezes"].items():
            if not isinstance(spans, list) or not all(
                    isinstance(x, list) and len(x) == 2 and all(is_nonneg_int(n) for n in x)
                    for x in spans):
                return False
        for a_id, adv in st["advisories"].items():
            if not isinstance(adv, dict) or adv.get("ecosystem") not in ECOSYSTEMS \
                    or adv.get("advisory_id") != a_id \
                    or not isinstance(adv.get("package"), str) \
                    or not isinstance(adv.get("ranges"), list) \
                    or not isinstance(adv.get("severity"), int) \
                    or not isinstance(adv.get("likelihood"), int) \
                    or not isinstance(adv.get("published_day"), int):
                return False
            for r in adv["ranges"]:
                for bound in (r["introduced"], r["fixed"]):
                    if bound is not None and not is_version(adv["ecosystem"], bound):
                        return False
        for d_id, advs in st["exposures"].items():
            if not isinstance(advs, dict) or d_id not in st["deployments"]:
                return False
            for a_id, opened in advs.items():
                if not isinstance(opened, int) or a_id not in st["advisories"]:
                    return False
        for row in st["closed"]:
            if not (isinstance(row, list) and len(row) == 4
                    and isinstance(row[0], str) and row[0] in st["deployments"]
                    and isinstance(row[1], str) and row[1] in st["advisories"]
                    and isinstance(row[2], int) and isinstance(row[3], int)):
                return False
        for key, table in st["requires"].items():
            eco = key_ok(key)
            if eco is None or not isinstance(table, dict):
                return False
            for text, reqs in table.items():
                if not isinstance(reqs, list):
                    return False
                for r in reqs:
                    if not isinstance(r, dict) or not is_package(r.get("package")) \
                            or not isinstance(r.get("range"), dict):
                        return False
                    for bound in (r["range"].get("introduced"), r["range"].get("fixed")):
                        if bound is not None and not is_version(eco, bound):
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
        PARSED.clear()
        REQ_CACHE.clear()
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
                "scans": [],
                "last_scan_day": None,
            }
        IDEM = {}
        save_state()
        truncate_idem()

    def apply_release(self, body):
        day = body["day"]
        if day < STATE["accepted_day"]:
            return err(409, "stale_time")
        eco = body.get("ecosystem", "plain")
        pkg, ver = body["package"], body["version"]
        key = pkey(eco, pkg)
        if release_text(key, ver) is not None:
            return err(409, "already_released")
        requires = body.get("requires", [])
        add_release(key, ver, requires)
        STATE["accepted_day"] = day
        return (201, {"release": {"ecosystem": eco, "package": pkg, "version": ver,
                                  "day": day, "requires": requires}})

    def apply_yank(self, body):
        day = body["day"]
        if day < STATE["accepted_day"]:
            return err(409, "stale_time")
        eco = body.get("ecosystem", "plain")
        key = pkey(eco, body["package"])
        released = release_text(key, body["version"])
        if released is None:
            return err(409, "unknown_release")
        if is_yanked(key, released):
            return err(409, "already_yanked")
        STATE["yanks"].setdefault(key, []).append(released)
        STATE["accepted_day"] = day
        return (200, {"yank": {"ecosystem": eco, "package": body["package"],
                               "version": released, "day": day}})

    def apply_freeze(self, caller, body):
        day = body["day"]
        if day < STATE["accepted_day"]:
            return err(409, "stale_time")
        dep = STATE["deployments"].get(body["deployment_id"])
        if dep is None or (caller.startswith("team:") and caller != "team:" + dep["team_id"]):
            return err(404, "not_found")
        STATE["freezes"].setdefault(dep["deployment_id"], []).append(
            [body["from"], body["until"]])
        STATE["accepted_day"] = day
        return (201, {"freeze": {"deployment_id": dep["deployment_id"],
                                 "from": body["from"], "until": body["until"], "day": day}})

    def apply_advisory(self, body):
        day = body["day"]
        if day < STATE["accepted_day"]:
            return err(409, "stale_time")
        aid = body["advisory_id"]
        if aid in STATE["advisories"]:
            return err(409, "already_exists")
        adv = {"advisory_id": aid, "ecosystem": body.get("ecosystem", "plain"),
               "package": body["package"],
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
            if release_text(pkey(p.get("ecosystem", "plain"), p["package"]),
                            p["version"]) is None:
                return err(409, "unknown_release")
        dep = STATE["deployments"][did]
        new = {pkey(p.get("ecosystem", "plain"), p["package"]): p["version"]
               for p in packages}
        old = dep["packages"]
        diff = {k: v for k, v in new.items() if old.get(k) != v}
        diff.update({k: None for k in old if k not in new})
        dep["scans"].append([day, diff])
        dep["packages"] = new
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
    print(f"exposure stage-3 listening on 0.0.0.0:{port}", flush=True)
    Server(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
