"""Vehicle model: parts, rigid body state, engines, thrusters and attitude control (Unity frame: x east, y up, z north)."""

import math

import numpy as np
from scipy.spatial.transform import Rotation as Rot
from scipy.optimize import lsq_linear

from parts import ARMS_OPEN, PARTS, ROPES, SETTINGS

CENTER = np.array([0, -600.0, 0])
GM = 8_456_800.0


def grav(r):
    return min(22.0, GM / r**2)


def dens(h):
    return 0.0 if h >= 500 else (math.exp(-max(h, 0) / 500) - math.exp(-1)) / (1 - math.exp(-1))


def engine_force(p, v):
    if p <= 0:
        return 0.0
    b = 600.0 - (min((v * 0.5 / p) ** 2, 450.0) if v > 0 else 0)
    f = p * b * 0.35
    return f - min(max(v, 0), f) * 0.45


def power_for(f, v, pmax=2.0):
    if f <= 0:
        return 0.0
    if engine_force(pmax, v) <= f:
        return pmax
    lo, hi = 0.0, pmax
    for _ in range(24):
        m = (lo + hi) / 2
        lo, hi = (m, hi) if engine_force(m, v) < f else (lo, m)
    return hi


def unit(a):
    a = np.asarray(a, float)
    return a / max(np.linalg.norm(a), 1e-9)


FUELM = {99: 0.035, 92: 0.025}


def bounded_lsq(A, b, lo, hi):
    """least squares with bounds; when the free solution already lies inside the bounds it is the answer and the slow solver is not needed"""
    f = np.linalg.solve(A.T @ A, A.T @ b)
    return f if (f >= lo).all() and (f <= hi).all() else lsq_linear(A, b, bounds=(lo, hi), method="bvls").x


class Rig:
    def __init__(s, guids):
        """guids: build id -> GUID of this run"""
        K = ("build_id", "id", "name", "group", "mass", "center", "origin", "R")
        s.P = {t: dict(zip(K, p)) for t, p in PARTS.items()}
        s.extra = dict(settings=SETTINGS, ropes=ROPES, op=ARMS_OPEN)
        for p in s.P.values():
            p["guid"] = guids[str(p["build_id"])]
        for t, p in s.P.items():
            p["center"] = np.array(p["center"])
            p["origin"] = np.array(p["origin"])
            p["Rm"] = np.array(p["R"])
            p["tag"] = t
        s.g = {t: p["guid"] for t, p in s.P.items()}
        s.ballast = {t: v["mass"] for t, v in s.extra.get("settings", {}).items() if "mass" in v}
        # the game makes an armour plate a part of the block it joins: it has no body and no telemetry of its own, so its mass is booked on that block
        s.carried = {}
        mate = {}
        for j in s.extra.get("joints", []):
            a, b = j[:2]
            if (
                a in s.P
                and b in s.P
                and s.P[a]["id"] in (24, 29, 32)
                and s.P[b]["id"] not in (24, 29, 32)
                and (
                    a not in mate
                    or np.linalg.norm(s.P[b]["center"] - s.P[a]["center"])
                    < np.linalg.norm(s.P[mate[a]]["center"] - s.P[a]["center"])
                )
            ):
                mate[a] = b
        for a, b in mate.items():
            s.carried[b] = s.carried.get(b, 0.0) + s.P[a]["mass"]
        # a fuel line hangs loosely between two engines and turns as it likes: it says nothing about the attitude of the rocket, so it is left out of the bodies
        # and its mass is booked on the engine it feeds
        s.loose = {t for t, p in s.P.items() if p["id"] == 96}
        for t in s.loose:
            L = [(b if a == t else a) for a, b, *_ in s.extra.get("joints", []) if t in (a, b)]
            if L:
                s.carried[L[-1]] = s.carried.get(L[-1], 0.0) + s.P[t]["mass"]
        Cmd.base = {
            (s.g[t], q): float(x) for t, v in s.extra.get("settings", {}).items() for q, x in v.items() if t in s.g
        }

    def group(s, *names):
        return [t for t, p in s.P.items() if p["group"] in names]

    def mass(s, t, d=None):
        p = s.P[t]
        m = s.ballast.get(t, p["mass"]) + s.carried.get(t, 0.0)
        if p["id"] in FUELM:
            cap = 100.0 if p["id"] == 99 else 10.0
            q = cap
            if d is not None and p["guid"] in d and d[p["guid"]].get("fuel_valid"):
                q = float(d[p["guid"]]["fuel"][0])
            m = p["mass"] - (cap - q) * FUELM[p["id"]]
        return m


class Body:
    def __init__(s, rig, tags, ref):
        s.r = rig
        s.tags = [t for t in tags if t not in rig.loose]
        s.ref = ref
        s.Rs = Rot.from_matrix(np.stack([rig.P[t]["Rm"] for t in s.tags])).inv()
        s.C = np.stack([rig.P[t]["center"] for t in s.tags])
        s.O = np.stack([rig.P[t]["origin"] for t in s.tags])
        s.G = [rig.P[t]["guid"] for t in s.tags]
        s.idx = np.arange(len(s.tags))
        s.lost = set()

    def state(s, d):
        """mass weighted COM state; R maps the as-built frame to the world"""
        ok = [i for i, g in enumerate(s.G) if g in d and i not in s.lost]
        if not ok:
            return None
        m = np.array([s.r.mass(s.tags[i], d) for i in ok])
        D = [d[s.G[i]] for i in ok]
        q = Rot.from_quat(np.array([x["rotation"] for x in D]))
        p = np.array([x["position"] for x in D], float)
        v = np.array([x["velocity"] for x in D], float)
        w = np.array([x["angular_velocity"] for x in D], float)
        rel = q * s.Rs[ok]
        off = rel.apply(s.C[ok] - s.O[ok])
        c = p + off
        vc = v + np.cross(w, off)
        M = m.sum()
        rp = d[s.r.g[s.ref]]
        ir = s.tags.index(s.ref)
        R = Rot.from_quat(rp["rotation"]) * s.Rs[ir]
        # blocks that broke off no longer belong to the body
        e0 = np.linalg.norm(R.inv().apply(c - rp["position"]) - (s.C[ok] - s.O[ir]), axis=1)
        bad = [ok[i] for i in np.nonzero(e0 > 2.0 + 0.15 * np.linalg.norm(s.C[ok] - s.O[ir], axis=1))[0]]
        if bad and len(bad) < 0.3 * len(ok):
            s.lost.update(bad)
            print("   lost", [s.tags[i] for i in bad][:8], flush=True)
            return s.state(d)
        # attitude: mass weighted average rotation is robust to local vibration
        try:
            R = rel.mean(weights=m)
        except Exception:
            pass
        com = (m[:, None] * c).sum(0) / M
        vel = (m[:, None] * vc).sum(0) / M
        cb = (m[:, None] * s.C[ok]).sum(0) / M
        r = s.C[ok] - cb
        I = np.array(
            [
                (m * (r[:, 1] ** 2 + r[:, 2] ** 2)).sum(),
                (m * (r[:, 0] ** 2 + r[:, 2] ** 2)).sum(),
                (m * (r[:, 0] ** 2 + r[:, 1] ** 2)).sum(),
            ]
        )
        L = (m[:, None] * np.cross(c - com, vc - vel)).sum(0)
        wb = R.inv().apply(L) / I
        up = com - CENTER
        rr = np.linalg.norm(up)
        up /= rr
        return dict(
            M=M,
            I=I,
            com=com,
            vel=vel,
            R=R,
            cb=cb,
            w=R.apply(wb),
            wb=wb,
            up=up,
            r=rr,
            h=rr - 600,
            n=len(ok),
            axis=R.apply([0, 1, 0]),
            tilt=math.degrees(math.acos(np.clip(R.apply([0, 1, 0]) @ up, -1, 1))),
            vr=float(vel @ up),
            vh=vel - (vel @ up) * up,
            bend=float(np.degrees((rel * R.inv()).magnitude()).max()),
            dev=(lambda e: (s.tags[ok[int(e.argmax())]], round(float(e.max()), 2)))(
                np.linalg.norm(R.inv().apply(c - com) - (s.C[ok] - cb), axis=1)
            ),
        )


class Cmd:
    base = {}  # block sliders set by the controller for the whole flight

    def __init__(s):
        s.keys = []
        s.sl = dict(Cmd.base)

    def key(s, g, n, v=1.0):
        s.keys.append((g, n) if v == 1.0 else (g, n, v))

    def slider(s, g, n, v):
        s.sl[(g, n)] = float(v)

    def out(s):
        return s.keys, [(g, n, v) for (g, n), v in s.sl.items()]


class Engines:
    """fixed engines along +/-body axis; differential throttle"""

    def __init__(s, rig, tags):
        s.r = rig
        s.tags = list(tags)
        s.pos = np.stack([rig.P[t]["center"] for t in tags])
        s.dir = np.stack([-rig.P[t]["Rm"][:, 2] for t in tags])
        s.p = np.zeros(len(tags))
        s.tau = np.zeros(3)
        s.f = np.zeros(3)

    def off(s):
        s.p[:] = 0
        s.tau = np.zeros(3)
        s.f = np.zeros(3)

    def allocate(s, st, force, tau, active=None, pmax=2.0, pmin=0.0, wt=1.0, prio=False, wf=1.0):
        """body-frame axial force and torque"""
        act = np.ones(len(s.tags), bool) if active is None else np.asarray(active, bool)
        v = float(st["vel"] @ st["axis"])
        fm = engine_force(pmax, v)
        s.off()
        if (force <= 0 and not prio) or not act.any():
            return
        ix = np.nonzero(act)[0]
        r = s.pos[ix] - st["cb"]
        T = np.cross(r, s.dir[ix]).T
        k = len(ix)
        Lev = max(np.abs(T[[0, 2]]).max(), 0.1)
        A = np.vstack([wf * np.ones(k), wt * T[0] / Lev * 2, wt * T[2] / Lev * 2, 0.03 * np.eye(k)])
        ev = np.clip(force / k, 0, fm)
        b = np.concatenate([[wf * force, wt * tau[0] / Lev * 2, wt * tau[2] / Lev * 2], 0.03 * ev * np.ones(k)])
        f = bounded_lsq(A, b, pmin * fm, fm + 1e-6)
        for i, fi in zip(ix, f):
            s.p[i] = power_for(fi, v, pmax)
        s.tau = T @ f
        s.f = s.dir[ix].T @ f

    IDLE = 0.01

    def emit(s, cmd):
        """The slider never goes down to zero: the game skips stopping the exhaust particles of an engine whose slider reads zero, and a
        shut down engine would keep smoking and glowing. Without its key the engine gives no thrust at any slider value.
        """
        for t, p in zip(s.tags, s.p):
            g = s.r.g[t]
            cmd.slider(g, "fthrust", min(2, max(s.IDLE, p)))
            if p > 0.004:
                cmd.key(g, "ThrustKey")


K_RCS = 3.5


class RCS:
    """Steering Thrusters: signed force along local +Y"""

    def __init__(s, rig, tags, fmax=3.0):
        s.r = rig
        s.tags = list(tags)
        s.pos = np.stack([rig.P[t]["center"] for t in tags])
        s.d = np.stack([rig.P[t]["Rm"][:, 1] for t in tags])
        s.fmax = fmax * K_RCS
        s.last = np.zeros(len(tags))

    def emit(s, cmd, st, F, tau, wF=1.0, wT=1.0, dead=0.15, lev=None):
        """F, tau in body frame"""
        T = np.cross(s.pos - st["cb"], s.d).T
        L = lev or max(np.abs(T).max(), 0.1)
        wF = np.broadcast_to(np.asarray(wF, float), (3,))
        A = np.vstack([wF[:, None] * s.d.T, wT * T / L, 0.02 * np.eye(len(s.tags))])
        b = np.concatenate([wF * np.asarray(F), wT * np.asarray(tau) / L, np.zeros(len(s.tags))])
        f = bounded_lsq(A, b, -s.fmax, s.fmax)
        s.last = f
        for t, fi in zip(s.tags, f):
            g = s.r.g[t]
            cmd.slider(g, "fthrust", abs(fi) / K_RCS if abs(fi) > dead else 0.0)
            if abs(fi) > dead:
                cmd.key(g, "LeftKey" if fi > 0 else "RightKey")
        return s.d.T @ f, T @ f


def attitude_torque(st, want, wn, zeta=1.0, roll=None, wroll=None, w_ff=None):
    """body torque that points the body +Y axis at `want`; roll: desired world direction of body +X"""
    R = st["R"]
    u = st["axis"]
    d = unit(want)
    ax = np.cross(u, d)
    s = np.linalg.norm(ax)
    c = float(np.clip(u @ d, -1, 1))
    ang = math.atan2(s, c)
    e = ax / s * ang if s > 1e-6 else (R.apply([1, 0, 0]) * ang if c < 0 else np.zeros(3))
    eb = R.inv().apply(e)
    wb = st["wb"] - (R.inv().apply(w_ff) if w_ff is not None else 0)
    rl = 0.0
    if roll is not None:
        x = R.apply([1, 0, 0])
        y = roll - (roll @ u) * u
        if np.linalg.norm(y) > 1e-3:
            y = unit(y)
            rl = math.atan2(float(np.cross(x, y) @ u), float(np.clip(x @ y, -1, 1)))
    wr = wroll or wn
    t = (
        np.array(
            [
                wn * wn * eb[0] - 2 * zeta * wn * wb[0],
                wr * wr * rl - 2 * zeta * wr * wb[1],
                wn * wn * eb[2] - 2 * zeta * wn * wb[2],
            ]
        )
        * st["I"]
    )
    return t, math.degrees(ang)


def slew_torque(st, want, wn=1.0, wmax=0.4, amax=0.2, roll=None, wroll=0.4):
    """rate limited pointing: accelerate at `amax` rad/s2 up to `wmax` rad/s, then brake onto the target"""
    R = st["R"]
    u = st["axis"]
    d = unit(want)
    ax = np.cross(u, d)
    s = np.linalg.norm(ax)
    c = float(np.clip(u @ d, -1, 1))
    ang = math.atan2(s, c)
    e = ax / s if s > 1e-6 else R.apply([1, 0, 0])
    w = min(wn * 0.5 * ang, wmax, math.sqrt(1.2 * amax * ang))
    wd = R.inv().apply(e * w)
    wb = st["wb"]
    rl = 0.0
    if roll is not None:
        x = R.apply([1, 0, 0])
        y = roll - (roll @ u) * u
        if np.linalg.norm(y) > 0.2:
            y = unit(y)
            rl = math.atan2(float(np.cross(x, y) @ u), float(np.clip(x @ y, -1, 1)))
    a = np.array([2 * wn * (wd[0] - wb[0]), 0, 2 * wn * (wd[2] - wb[2])])
    n = np.linalg.norm(a)
    a = a * min(1, amax / max(n, 1e-9))
    a[1] = float(np.clip(wroll * wroll * rl - 2 * wroll * wb[1], -0.5, 0.5))
    return a * st["I"], math.degrees(ang)


def track_torque(st, want, wo, wn=0.6, wmax=0.22, amax=0.035, roll=None):
    """slow pointing with thrusters only: follow `want`, which itself turns with the world rate `wo`"""
    R = st["R"]
    u = st["axis"]
    d = unit(want)
    ax = np.cross(u, d)
    s = np.linalg.norm(ax)
    c = float(np.clip(u @ d, -1, 1))
    ang = math.atan2(s, c)
    e = ax / s if s > 1e-6 else R.apply([1, 0, 0])
    w = min(wn * 0.5 * ang, wmax, math.sqrt(1.2 * amax * ang))
    wd = R.inv().apply(e * w + wo)
    wb = st["wb"]
    rl = 0.0
    if roll is not None:
        x = R.apply([1, 0, 0])
        y = roll - (roll @ u) * u
        if np.linalg.norm(y) > 0.2:
            y = unit(y)
            rl = math.atan2(float(np.cross(x, y) @ u), float(np.clip(x @ y, -1, 1)))
    a = np.array([2 * wn * (wd[0] - wb[0]), 0, 2 * wn * (wd[2] - wb[2])])
    n = np.linalg.norm(a)
    a = a * min(1, 2 * amax / max(n, 1e-9))
    a[1] = float(np.clip(0.16 * rl - 0.8 * (wb[1] - (wd[1] if roll is not None else 0)), -0.3, 0.3))
    return a * st["I"], math.degrees(ang)
