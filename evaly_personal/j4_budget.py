"""Comptabilité décimale du lot. Réserver le maximum du prochain tour avant de l’envoyer."""

from collections import defaultdict
from decimal import Decimal

from benchmark.storage import _sum_money

from . import j4_chat
from .codec import Refusal, require
from .j4_protocol import LIMITS
from .pairs import _json_number


def _portable(value):
    # Un arrêt doit laisser le montant décimal exact, même si le total ne tient pas dans sf-canon.
    try:
        return _json_number(value)
    except Refusal:
        return None


class Budget:
    def __init__(self, plan, lot):
        pin = plan["binding"]
        cap = plan["draft"]["global_cost_cap_usd"] if lot == "j4a" else pin["j4b_cost_cap_usd"]
        self.cap = Decimal(str(cap))
        self.reserve = Decimal(str(pin["max_request_cost_usd"]))
        self.timeout = pin["timeout_s"]
        self.total = Decimal(0)
        self.costs = defaultdict(Decimal)
        self.seconds = defaultdict(Decimal)
        self.requests = 0
        self.pending: str | None = None

    def allowance(self, arm, elapsed):
        require(self.pending is None, "unknown_cost")
        require(_sum_money((self.total, self.reserve)) <= self.cap, "global_cost_cap")
        timeout = self.timeout
        if arm in ("B", "C", "D"):
            require(_sum_money((self.costs[arm], self.reserve)) <= LIMITS["cost_usd"], "arm_cost_cap")
            remaining = LIMITS["elapsed_s"] - self.seconds[arm] - elapsed
            require(remaining > 0, "arm_time_cap")
            timeout = min(timeout, float(remaining))
        return timeout

    def before(self, arm, elapsed):
        timeout = self.allowance(arm, elapsed)
        self.requests += 1
        self.pending = arm
        return timeout

    def charge(self, arm, response):
        require(self.pending == arm, "unknown_cost")
        price = j4_chat.cost(response)
        self.total = _sum_money((self.total, price))
        self.costs[arm] = _sum_money((self.costs[arm], price))
        self.pending = None
        require(price <= self.reserve, "request_bound_exceeded")

    def finish(self, arm, elapsed):
        self.seconds[arm] += elapsed
        if arm in ("B", "C", "D"):
            require(self.seconds[arm] <= LIMITS["elapsed_s"], "arm_time_cap")

    def receipt(self):
        arms = {arm: dict(cost_usd=None if arm == self.pending else _portable(self.costs[arm]),
                          known_cost_usd=format(self.costs[arm], "f"),
                          elapsed_s=_portable(self.seconds[arm]))
                for arm in sorted(self.costs.keys() | self.seconds.keys())}
        return dict(cost_known=self.pending is None, cost_usd=None if self.pending else _portable(self.total),
                    known_cost_usd=format(self.total, "f"), reserved_per_request_usd=_json_number(self.reserve),
                    requests=self.requests, arms=arms)
