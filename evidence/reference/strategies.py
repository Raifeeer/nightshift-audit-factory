"""Alternative plan strategies for stage 1, compared against the §14 starting policy.

Each strategy is a subclass of `Policy14` that overrides only the version choice (and, where
noted, the ranking). A strategy is kept only if it lowers the loss on seeds the builder did
not tune on, without breaking a rule (the simulator's `audit` checks that).
"""
from __future__ import annotations

import world_1 as sim
from policy14_service import Policy14


class CloseAll(Policy14):
    """Pick, for a (deployment, package) upgrade, the oldest released version newer than the
    running one that lies outside the ranges of *every* advisory the deployment is currently
    open to on that package. Falls back to §14 when no such version exists."""

    def _target(self, deployment_id, advisory_id, package, running):
        open_advs = [a for a in self.open[deployment_id]
                     if self.advisories[a]["package"] == package]
        all_outside = [v for v in self.releases.get(package, ())
                       if sim.version(v) > sim.version(running)
                       and all(not sim.inside(v, self.advisories[a]["ranges"])
                               for a in open_advs)]
        if all_outside:
            return min(all_outside, key=sim.version)
        return super()._target(deployment_id, advisory_id, package, running)
