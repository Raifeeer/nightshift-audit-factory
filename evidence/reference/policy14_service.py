"""The stage-1 Exposure starting policy (§14) as an in-process reference service.

This is the "build of the starting policy" the participant guide asks for: a faithful
implementation of every stage-1 rule, with the §14 decision rule choosing each day's plan.
It exposes the same minimal surface the simulator's `world_1.Http` exposes
(`reset`, `post`, `get`, `close`), so a `world_1.World` can be played directly against it to
obtain the starting policy's loss for any quarter, with the simulator's own arithmetic and
its own rule checking — the exact counterpart to playing the delivered service over HTTP.
"""
from __future__ import annotations

import world_1 as sim


class Policy14:
    """Reference service. One instance plays one quarter (reset per quarter)."""

    def __init__(self):
        self._fresh()

    # ---- state ----------------------------------------------------------------------

    def _fresh(self) -> None:
        self.teams: dict[str, str] = {}              # team_id -> token
        self.deployments: dict[str, dict] = {}       # id -> {deployment_id, team_id, criticality, windows}
        self.tokens: dict[str, object] = {}          # token -> "feed" | "scanner" | "ops" | ("team", id)
        self.releases: dict[str, set] = {}           # package -> set(version)
        self.advisories: dict[str, dict] = {}        # advisory_id -> {...}
        self.by_package: dict[str, list] = {}        # package -> [advisory_id]
        self.scans: dict[str, dict] = {}             # deployment_id -> {package: version}
        self.last_scan_day: dict[str, int | None] = {}
        self.open: dict[str, dict] = {}              # deployment_id -> {advisory_id: exposure}
        self.plans: dict[int, dict] = {}             # day -> plan
        self.accepted = 0

    # ---- the Http surface the simulator uses ----------------------------------------

    def reset(self, body: dict) -> None:
        self._fresh()
        self.teams = {t["team_id"]: t["token"] for t in body["teams"]}
        self.deployments = {
            d["deployment_id"]: {"deployment_id": d["deployment_id"],
                                 "team_id": d["team_id"],
                                 "criticality": d["criticality"],
                                 "windows": list(d["windows"])}
            for d in body["deployments"]}
        self.tokens = {t["token"]: ("team", t["team_id"]) for t in body["teams"]}
        self.tokens[body["feed_token"]] = "feed"
        self.tokens[body["scanner_token"]] = "scanner"
        self.tokens[body["ops_token"]] = "ops"
        self.open = {d: {} for d in self.deployments}
        self.accepted = 0

    def close(self) -> None:
        return None

    def post(self, path: str, token: str, body: dict, key: str) -> tuple[int, dict]:
        del key  # the simulator never replays; idempotency does not affect the loss
        if path == "/releases":
            return self._release(body)
        if path == "/advisories":
            return self._advisory(body)
        if path.startswith("/advisories/") and path.endswith("/exploited"):
            return self._exploit(path, body)
        if path.startswith("/deployments/") and path.endswith("/scans"):
            return self._scan(path, body)
        if path.startswith("/deployments/") and path.endswith("/changes"):
            return self._change(path, body)
        if path == "/tokens":
            return self._token(body)
        if path == "/plans":
            return self._plan(body)
        return 404, {"error": {"code": "not_found", "message": path}}

    def get(self, path: str, token: str, **params) -> dict:
        del token
        if path == "/exposures":
            return self._exposures(params)
        if path == "/summary":
            return self._summary()
        if path.startswith("/deployments/"):
            return {"deployment": self._deployment(path.rsplit("/", 1)[1])}
        if path.startswith("/advisories/"):
            return {"advisory": self.advisories[path.rsplit("/", 1)[1]]}
        return {}

    # ---- exposures ------------------------------------------------------------------

    def _recompute(self, deployment_id: str, day: int) -> None:
        running = self.scans.get(deployment_id, {})
        holding: dict[str, tuple[str, str]] = {}
        for package, version in running.items():
            for advisory_id in self.by_package.get(package, ()):
                if sim.inside(version, self.advisories[advisory_id]["ranges"]):
                    holding[advisory_id] = (package, version)
        held = self.open[deployment_id]
        for advisory_id in [a for a in held if a not in holding]:
            del held[advisory_id]
        for advisory_id, (package, version) in holding.items():
            if advisory_id in held:
                held[advisory_id]["version"] = version
            else:
                held[advisory_id] = {"package": package, "version": version,
                                     "opened_day": day}

    def _rows(self, deployment_id: str | None = None) -> list[dict]:
        rows = []
        for did in sorted(self.open):
            if deployment_id is not None and did != deployment_id:
                continue
            for aid in sorted(self.open[did]):
                exposure = self.open[did][aid]
                advisory = self.advisories[aid]
                due = sim.fix_by(exposure["opened_day"], advisory["severity"])
                rows.append({
                    "deployment_id": did, "advisory_id": aid,
                    "package": advisory["package"], "version": exposure["version"],
                    "opened_day": exposure["opened_day"], "fix_by": due,
                    "exploited": advisory["exploited_day"] is not None,
                    "overdue": self.accepted > due,
                })
        return rows

    def _exposures(self, params: dict) -> dict:
        rows = self._rows(params.get("deployment_id"))
        after = params.get("after")
        if after:
            key = tuple(after.split("/"))
            rows = [r for r in rows
                    if (r["deployment_id"], r["advisory_id"]) > key]
        limit = int(params.get("limit", 100))
        return {"exposures": rows[:limit], "has_more": len(rows) > limit}

    # ---- the endpoints --------------------------------------------------------------

    def _release(self, body: dict) -> tuple[int, dict]:
        package, version, day = body["package"], body["version"], body["day"]
        self.releases.setdefault(package, set()).add(version)
        self.accepted = max(self.accepted, day)
        return 201, {"release": {"package": package, "version": version, "day": day}}

    def _advisory(self, body: dict) -> tuple[int, dict]:
        advisory_id = body["advisory_id"]
        advisory = {"advisory_id": advisory_id, "package": body["package"],
                    "ranges": body["ranges"], "severity": body["severity"],
                    "likelihood": body["likelihood"], "published_day": body["day"],
                    "exploited_day": None}
        self.advisories[advisory_id] = advisory
        self.by_package.setdefault(body["package"], []).append(advisory_id)
        for deployment_id, packages in self.scans.items():
            if packages and body["package"] in packages:
                self._recompute(deployment_id, body["day"])
        self.accepted = max(self.accepted, body["day"])
        return 201, {"advisory": advisory}

    def _exploit(self, path: str, body: dict) -> tuple[int, dict]:
        advisory_id = path.split("/")[2]
        self.advisories[advisory_id]["exploited_day"] = body["day"]
        self.accepted = max(self.accepted, body["day"])
        return 200, {"advisory": self.advisories[advisory_id]}

    def _scan(self, path: str, body: dict) -> tuple[int, dict]:
        deployment_id = path.split("/")[2]
        packages = {p["package"]: p["version"] for p in body["packages"]}
        self.scans[deployment_id] = packages
        self.last_scan_day[deployment_id] = body["day"]
        self._recompute(deployment_id, body["day"])
        self.accepted = max(self.accepted, body["day"])
        return 200, {"deployment": self._deployment(deployment_id)}

    def _change(self, path: str, body: dict) -> tuple[int, dict]:
        deployment_id = path.split("/")[2]
        row = self.deployments[deployment_id]
        if "criticality" in body:
            row["criticality"] = body["criticality"]
        if "windows" in body:
            row["windows"] = list(body["windows"])
        self.accepted = max(self.accepted, body["day"])
        return 200, {"deployment": self._deployment(deployment_id)}

    def _token(self, body: dict) -> tuple[int, dict]:
        if "role" in body:
            caller = body["role"]
            self.tokens[body["token"]] = caller
        else:
            self.tokens[body["token"]] = ("team", body["team_id"])
        self.accepted = max(self.accepted, body["day"])
        return 200, {"token": {"team_id": body.get("team_id", ""), "day": body["day"]}}

    def _plan(self, body: dict) -> tuple[int, dict]:
        day, slots = body["day"], body["slots"]
        upgrades: list[dict] = []
        done: set[tuple[str, str]] = set()
        candidates = []
        for deployment_id in sorted(self.deployments):
            deployment = self.deployments[deployment_id]
            if day % 7 not in deployment["windows"]:
                continue
            for advisory_id in sorted(self.open.get(deployment_id, {})):
                exposure = self.open[deployment_id][advisory_id]
                advisory = self.advisories[advisory_id]
                package, running = advisory["package"], exposure["version"]
                if not any(sim.version(v) > sim.version(running)
                           and not sim.inside(v, advisory["ranges"])
                           for v in self.releases.get(package, ())):
                    continue
                due = sim.fix_by(exposure["opened_day"], advisory["severity"])
                w = sim.weight(deployment["criticality"], advisory["severity"],
                               advisory["exploited_day"], day, due=due)
                candidates.append((w, deployment_id, advisory_id, package))
        candidates.sort(key=lambda t: (-t[0], t[1], t[2]))
        for _, deployment_id, advisory_id, package in candidates:
            if len(upgrades) >= slots:
                break
            if (deployment_id, package) in done:
                continue
            running = self.open[deployment_id][advisory_id]["version"]
            target = self._target(deployment_id, advisory_id, package, running)
            upgrades.append({"deployment_id": deployment_id, "package": package,
                             "version": target})
            done.add((deployment_id, package))
        plan = {"day": day, "slots": slots, "upgrades": upgrades}
        self.plans[day] = plan
        self.accepted = max(self.accepted, day)
        return 201, {"plan": plan}

    def _target(self, deployment_id: str, advisory_id: str, package: str, running: str) -> str:
        """§14: the oldest released version newer than `running` outside every range of the
        one advisory. Override for alternative strategies."""
        del deployment_id
        advisory = self.advisories[advisory_id]
        return min((v for v in self.releases.get(package, ())
                    if sim.version(v) > sim.version(running)
                    and not sim.inside(v, advisory["ranges"])), key=sim.version)

    # ---- read endpoints (used by audit) ---------------------------------------------

    def _deployment(self, deployment_id: str) -> dict:
        row = self.deployments[deployment_id]
        packages = {**row, "packages": [
            {"package": p, "version": v}
            for p, v in sorted(self.scans.get(deployment_id, {}).items())],
            "last_scan_day": self.last_scan_day.get(deployment_id)}
        return packages

    def _summary(self) -> dict:
        rows = self._rows()
        risk = 0
        for row in rows:
            advisory = self.advisories[row["advisory_id"]]
            due = row["fix_by"]
            risk += sim.weight(self.deployments[row["deployment_id"]]["criticality"],
                               advisory["severity"], advisory["exploited_day"],
                               self.accepted, due=due)
        return {"day": self.accepted,
                "open_exposures": len(rows),
                "overdue": sum(r["overdue"] for r in rows),
                "exploited_open": sum(r["exploited"] for r in rows),
                "risk": risk}
