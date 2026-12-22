"""Temporal smoothing filters."""
from __future__ import annotations

import math


class LowPass:
    def __init__(self):
        self.y: float | None = None

    def __call__(self, x: float, alpha: float) -> float:
        self.y = x if self.y is None else alpha * x + (1.0 - alpha) * self.y
        return self.y


class OneEuro:
    """One-Euro filter (Casiez et al., CHI 2012).

    Low jitter when the signal is slow, low lag when it moves fast: the cutoff
    frequency rises with the (filtered) speed of the signal.
    """

    def __init__(self, min_cutoff: float = 1.0, beta: float = 0.5, d_cutoff: float = 1.0):
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff
        self.reset()

    def reset(self) -> None:
        self._x = LowPass()
        self._dx = LowPass()
        self._t: float | None = None
        self.speed = 0.0

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2.0 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, x: float, t: float) -> float:
        if self._t is None or t <= self._t:
            self._t = t
            self._dx.y = 0.0
            return self._x(x, 1.0)
        dt = t - self._t
        self._t = t
        prev = self._x.y if self._x.y is not None else x
        dx = (x - prev) / dt
        edx = self._dx(dx, self._alpha(self.d_cutoff, dt))
        self.speed = edx
        cutoff = self.min_cutoff + self.beta * abs(edx)
        return self._x(x, self._alpha(cutoff, dt))


class OneEuro2D:
    def __init__(self, min_cutoff: float = 1.0, beta: float = 0.5):
        self.fx = OneEuro(min_cutoff, beta)
        self.fy = OneEuro(min_cutoff, beta)

    def configure(self, min_cutoff: float, beta: float) -> None:
        for f in (self.fx, self.fy):
            f.min_cutoff, f.beta = min_cutoff, beta

    def reset(self) -> None:
        self.fx.reset()
        self.fy.reset()

    def __call__(self, x: float, y: float, t: float) -> tuple[float, float]:
        return self.fx(x, t), self.fy(y, t)

    @property
    def velocity(self) -> tuple[float, float]:
        return self.fx.speed, self.fy.speed
