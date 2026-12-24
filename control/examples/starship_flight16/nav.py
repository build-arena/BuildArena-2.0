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
