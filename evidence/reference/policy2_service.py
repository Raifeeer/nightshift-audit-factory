"""The stage-2 starting policy (stage-2.md "A starting policy") as an in-process reference
service playable by `world_2.World`. Packages are keyed `ecosystem/package`; versions are
compared in their ecosystem's order; yanked releases are never targets; frozen deployments
get no upgrade; slots are counted per stage-2 "Plans"."""
from __future__ import annotations

import world_2 as sim

from policy14_service import Policy14


def key_of(row):
    return f"{row.get('ecosystem', 'plain')}/{row['package']}"


def split(key):
    e, p = key.split("/")
    return {"ecosystem": e, "package": p}


class Policy2(Policy14):
    def _fresh(self):
        super()._fresh()
        self.yanked = {}      # key -> [versions]
        self.freezes = {}     # deployment -> [(from, until)]

    # --- ingestion with ecosystems
    def post(self, path, token, body, key):
        if path == "/yanks":
            k = key_of(body)
            self.yanked.setdefault(k, []).append(body["version"])
            self.accepted = max(self.accepted, body["day"])
            return 200, {"yank": {**split(k), "version": body["version"], "day": body["day"]}}
        if path == "/freezes":
            self.freezes.setdefault(body["deployment_id"], []).append((body["from"], body["until"]))
            self.accepted = max(self.accepted, body["day"])
            return 201, {"freeze": body}
        return super().post(path, token, body, key)

    def _release(self, body):
        k = key_of(body)
        self.releases.setdefault(k, []).append(body["version"])
        self.accepted = max(self.accepted, body["day"])
        return 201, {"release": {**split(k), "version": body["version"], "day": body["day"]}}

    def _advisory(self, body):
        k = key_of(body)
        aid = body["advisory_id"]
        adv = {"advisory_id": aid, **split(k), "ranges": body["ranges"],
               "severity": body["severity"], "likelihood": body["likelihood"],
               "published_day": body["day"], "exploited_day": None, "key": k}
        self.advisories[aid] = adv
        self.by_package.setdefault(k, []).append(aid)
        for d, pk in self.scans.items():
            if k in pk:
                self._recompute(d, body["day"])
        self.accepted = max(self.accepted, body["day"])
        return 201, {"advisory": adv}

    def _scan(self, path, body):
        d = path.split("/")[2]
        self.scans[d] = {key_of(p): p["version"] for p in body["packages"]}
        self.last_scan_day[d] = body["day"]
        self._recompute(d, body["day"])
        self.accepted = max(self.accepted, body["day"])
        return 200, {"deployment": self._deployment(d)}

    def _deployment(self, d):
        row = self.deployments[d]
        pk = [{**split(k), "version": v} for k, v in
              sorted(self.scans.get(d, {}).items(), key=lambda kv: tuple(kv[0].split("/")))]
        return {**row, "packages": pk, "last_scan_day": self.last_scan_day.get(d)}

    def _recompute(self, d, day):
        holding = {}
        for k, v in self.scans.get(d, {}).items():
            for aid in self.by_package.get(k, ()):
                if sim.inside(k.split("/")[0], v, self.advisories[aid]["ranges"]):
                    holding[aid] = (k, v)
        held = self.open[d]
        for aid in [a for a in held if a not in holding]:
            del held[aid]
        for aid, (k, v) in holding.items():
            if aid in held:
                held[aid]["version"] = v
            else:
                held[aid] = {"key": k, "version": v, "opened_day": day}

    def _rows(self, deployment_id=None):
        rows = []
        for did in sorted(self.open):
            if deployment_id is not None and did != deployment_id:
                continue
            for aid in sorted(self.open[did]):
                e = self.open[did][aid]
                adv = self.advisories[aid]
                due = sim.fix_by(e["opened_day"], adv["severity"])
                rows.append({"deployment_id": did, "advisory_id": aid, **split(e["key"]),
                             "version": e["version"], "opened_day": e["opened_day"],
                             "fix_by": due, "exploited": adv["exploited_day"] is not None,
                             "overdue": self.accepted > due})
        return rows

    def _exposures(self, params):
        rows = self._rows(params.get("deployment_id"))
        if params.get("ecosystem"):
            rows = [r for r in rows if r["ecosystem"] == params["ecosystem"]]
        after = params.get("after")
        if after:
            kk = tuple(after.split("/"))
            rows = [r for r in rows if (r["deployment_id"], r["advisory_id"]) > kk]
        limit = int(params.get("limit", 100))
        return {"exposures": rows[:limit], "has_more": len(rows) > limit}

    # --- planning
    def _closers(self, k, running, adv):
        eco = k.split("/")[0]
        gone = self.yanked.get(k, ())
        out = []
        for v in self.releases.get(k, ()):
            if sim.order(eco, v) > sim.order(eco, running) and not sim.inside(eco, v, adv["ranges"]) \
               and not any(sim.same(eco, v, y) for y in gone):
                out.append(v)
        out.sort(key=lambda v: sim.order(eco, v))
        return out

    def _choose(self, d, aid, k, running, taken):
        """Oldest closer keeping slots; `taken` is the set of slot keys already used."""
        adv = self.advisories[aid]
        eco = k.split("/")[0]
        for v in self._closers(k, running, adv):
            slot = (k, sim.order(eco, v)) if eco != "plain" else None
            if slot is not None and slot in taken:
                return v, slot
        for v in self._closers(k, running, adv):
            slot = (k, sim.order(eco, v)) if eco != "plain" else ("plain", d, k)
            if slot in taken or len(taken) < self._slots:
                return v, slot
        return None, None

    def _plan(self, body):
        day, slots = body["day"], body["slots"]
        self._slots = slots
        cands = []
        for d in sorted(self.deployments):
            dep = self.deployments[d]
            if day % 7 not in dep["windows"]:
                continue
            if any(a <= day <= b for a, b in self.freezes.get(d, ())):
                continue
            for aid in sorted(self.open.get(d, {})):
                e = self.open[d][aid]
                adv = self.advisories[aid]
                if not self._closers(e["key"], e["version"], adv):
                    continue
                due = sim.fix_by(e["opened_day"], adv["severity"])
                w = sim.weight(dep["criticality"], adv["severity"], adv["exploited_day"], day, due=due)
                cands.append((w, d, aid, e["key"]))
        cands.sort(key=lambda t: (-t[0], t[1], t[2]))
        upgrades, done, taken = [], set(), set()
        for _, d, aid, k in cands:
            if (d, k) in done:
                continue
            running = self.open[d][aid]["version"]
            v, slot = self._choose(d, aid, k, running, taken)
            if v is None:
                continue
            taken.add(slot)
            upgrades.append({"deployment_id": d, **split(k), "version": v})
            done.add((d, k))
        plan = {"day": day, "slots": slots, "upgrades": upgrades}
        self.plans[day] = plan
        self.accepted = max(self.accepted, day)
        return 201, {"plan": plan}

    def _summary(self):
        return super()._summary()
