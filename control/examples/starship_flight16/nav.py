"""Guidance helpers shared by the stages."""

import math

import numpy as np

from rig import CENTER, GM, dens, grav


def local(p):
    d = p - CENTER
    r = np.linalg.norm(d)
    return d / r, r, r - 600


def propagate(p, v, T=120, dt=0.25, stop_h=0.0, drag=True):
    p = np.array(p, float)
    v = np.array(v, float)
    t = 0

    def acc(p, v):
        u, r, h = local(p)
        a = -grav(r) * u
        if drag and h < 500:
            a = a - 0.123 * dens(h) * v
        return a

    while t < T:
        a = acc(p, v)
        pm = p + 0.5 * dt * v
        vm = v + 0.5 * dt * a
        am = acc(pm, vm)
        p = p + dt * vm
        v = v + dt * am
        t += dt
        if local(p)[2] <= stop_h:
            break
    return p, v, t


def elements(p, v):
    r = p - CENTER
    R_ = np.linalg.norm(r)
    e = v @ v / 2 - GM / R_
    h = np.linalg.norm(np.cross(r, v))
    if e >= 0:
        return 1e9, h * h / (2 * GM)
    a = -GM / (2 * e)
    ec = math.sqrt(max(0, 1 - h * h / (GM * a)))
    return a * (1 + ec) - 600, a * (1 - ec) - 600


def snap_plan(T, N=17):
    """minimum snap path from (position, speed, acceleration, jerk) to rest at the origin in T seconds: matrices that give its snap and its acceleration at N times from those four values"""
    d = lambda n, k, q: math.prod(range(n - k + 1, n + 1)) * q ** (n - k) if n >= k else 0.0
    F = np.diag([1.0, 1.0, 0.5, 1 / 6])
    A = np.array([[d(n, k, T) for n in range(4, 8)] for k in range(4)])
    B = np.array([[d(n, k, T) for n in range(4)] for k in range(4)]) @ F
    C = np.vstack([F, -np.linalg.solve(A, B)])
    q = np.linspace(0, T, N)
    return (
        T,
        np.array([[d(n, 4, x) for n in range(8)] for x in q]) @ C,
        np.array([[d(n, 2, x) for n in range(8)] for x in q]) @ C,
    )
