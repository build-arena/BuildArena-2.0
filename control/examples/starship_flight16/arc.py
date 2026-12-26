"""braking arc of the ship: constant thrust, tilt changes evenly with time (the "linear tangent" law of real launchers). Plain floats, plane of the orbit, origin in the middle of the planet, x east, y up at the pad"""

import math

import numpy as np


GM = 8456800.0
E1 = math.exp(-1)


def ac(x, y, vx, vy):
    r = math.hypot(x, y)
    g = min(22.0, GM / r / r) / r
    h = r - 600
    d = 0.123 * (math.exp(-max(h, 0) / 500) - E1) / (1 - E1) if h < 500 else 0.0
    return -g * x - d * vx, -g * y - d * vy


def coast(S, T, dt=0.1):
    x, y, vx, vy = S
    n = max(1, int(math.ceil(abs(T) / dt)))
    dt = T / n
    for _ in range(n):
        a, b = ac(x, y, vx, vy)
        xm, ym, um, wm = x + 0.5 * dt * vx, y + 0.5 * dt * vy, vx + 0.5 * dt * a, vy + 0.5 * dt * b
        a, b = ac(xm, ym, um, wm)
        x += dt * um
        y += dt * wm
        vx += dt * a
        vy += dt * b
    return x, y, vx, vy


def flip(S, A, th, w, th0, thr, am, dt=0.1, rec=None, t0=0.0):
    """turn from tilt th (rate w) to th0 with at most am rad/s2 while the engines push with the part thr of their thrust"""
    x, y, vx, vy = S
    t = 0.0
    while t < 12.0:
        e = th0 - th
        wd = math.copysign(math.sqrt(1.6 * am * abs(e)), e)
        a_ = max(-am, min(am, (wd - w) / 0.25))
        w += a_ * dt
        th += w * dt
        t += dt
        g = ac(x, y, vx, vy)
        p = thr * A
        vx += dt * (g[0] + p * math.sin(th))
        vy += dt * (g[1] + p * math.cos(th))
        x += dt * vx
        y += dt * vy
        if rec is not None:
            rec.append((t0 + t, x, y, vx, vy, th, thr))
        if abs(th0 - th) < 0.06:
            break
    return (x, y, vx, vy), t, w


def arc(S, A, th0, th1, tf, mdot=0.0, dt=0.15, rec=None, t0=0.0):
    x, y, vx, vy = S
    n = max(2, int(math.ceil(tf / dt)))
    dt = tf / n
    for i in range(n):
        q = (i + 0.5) * dt
        th = th0 + (th1 - th0) * q / tf
        p = A / (1 - mdot * q)
        sx, cy = p * math.sin(th), p * math.cos(th)
        a, b = ac(x, y, vx, vy)
        a += sx
        b += cy
        xm, ym, um, wm = x + 0.5 * dt * vx, y + 0.5 * dt * vy, vx + 0.5 * dt * a, vy + 0.5 * dt * b
        a, b = ac(xm, ym, um, wm)
        a += sx
        b += cy
        x += dt * um
        y += dt * wm
        vx += dt * a
        vy += dt * b
        if rec is not None:
            rec.append((t0 + q + 0.5 * dt, x, y, vx, vy, th, 1.0))
    return x, y, vx, vy


W = (1 / 20.0, 1 / 20.0, 1 / 4.0, 1 / 4.0)


def solve(f, u, goal, lo, hi, step, it=12, tol=0.02, reg=()):
    """damped Newton iteration for four unknowns. f(u) -> end state. reg: (number, wanted value, weight) keeps an unknown near a value"""
    u = np.array(u, float)
    lo = np.array(lo, float)
    hi = np.array(hi, float)
    g = np.array(goal, float)
    w = np.array(W)
    r = lambda u: np.concatenate([(np.array(f(u)) - g) * w, [(u[i] - c) * k for i, c, k in reg]])
    e = r(u)
    n = float(np.linalg.norm(e))
    for _ in range(it):
        if n < tol:
            break
        J = np.empty((4 + len(reg), len(u)))
        for j in range(len(u)):
            v = u.copy()
            v[j] += step[j]
            J[:, j] = (r(v) - e) / step[j]
        D = np.diag(1 / np.array(step) / 200.0)
        d = -np.linalg.lstsq(np.vstack([J, D * 0.02]), np.concatenate([e, np.zeros(len(u))]), rcond=None)[0]
        k = 1.0
        ok = False
        for _ in range(6):
            v = np.clip(u + k * d, lo, hi)
            e2 = r(v)
            n2 = float(np.linalg.norm(e2))
            if n2 < n:
                ok = True
                break
            k *= 0.5
        if not ok:
            break
        u, e, n = v, e2, n2
    return u, n
