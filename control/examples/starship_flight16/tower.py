"""Launch tower control: two swinging catch arms on a rope hoisted carriage, and the transporter that takes the booster away."""

import math

import numpy as np
from scipy.spatial.transform import Rotation as Rot


def relz(rig, d, t, p):
    """rotation of part t against part p about t's own z axis, degrees, 0 as built"""
    R = lambda q: Rot.from_quat(d[rig.g[q]]["rotation"]) * Rot.from_matrix(rig.P[q]["Rm"]).inv()
    return math.degrees((R(p).inv() * R(t)).as_rotvec() @ rig.P[t]["Rm"][:, 2])


class Prof:
    """speed and acceleration limited set point"""

    def __init__(s, x=0.0, v=6.0, a=2.5):
        s.x = x
        s.vm = v
        s.a = a
        s.v = 0.0

    def go(s, x, dt):
        e = x - s.x
        w = math.copysign(min(s.vm, math.sqrt(2 * s.a * abs(e)) * 0.9), e) if abs(e) > 1e-3 else 0.0
        s.v += float(np.clip(w - s.v, -s.a * dt, s.a * dt))
        s.x += s.v * dt
        if abs(x - s.x) < 0.03 and abs(s.v) < 0.2:
            s.x = x
            s.v = 0.0
        return s.x == x


class Arms:
    """angle of an arm: degrees counterclockwise seen from above, 0 = closed on the booster"""

    J = dict(n=(("hn0", "brk0", -1), ("hn1", "brk1", -1)), s=(("hs0", "brk0", 1), ("hs1", "brk1", 1)))

    def __init__(s, rig, v=6.0, a=2.5):
        s.r = rig
        o = float(rig.extra.get("op", 0.0))
        s.o = dict(n=o, s=-o)
        s.p = dict(n=Prof(o, v, a), s=Prof(-o, v, a))
        s.t = None
        s.q = {}

    def measure(s, d):
        s.q = {k: [s.o[k] + sg * relz(s.r, d, h, b) for h, b, sg in L] for k, L in s.J.items()}
        return s.q

    TAU = 1.2
    f = None
    on = None

    def to(s, cmd, t, d, n, so, kp=0.8):
        """the arms are heavy and swing on their hinges at about 1 Hz: a hinge that follows this swing drives it until the arm breaks off.
        So they move by feed forward, and are trimmed on the slow average of the error at a limited speed"""
        dt = 0.0 if s.t is None else min(0.2, t - s.t)
        s.t = t
        s.measure(d)
        ok = True
        if s.f is None:
            s.f = {}
            s.on = {}
        for k, want in (("n", n), ("s", so)):
            ok &= s.p[k].go(want, dt)
            # both hinges of an arm get one command, they are coupled by the arm
            q = sum(s.q[k]) / 2
            e = s.p[k].x - q
            f = s.f.setdefault(k, e)
            s.f[k] = f = f + (e - f) * min(1.0, dt / s.TAU)
            mv = s.p[k].v != 0
            s.on[k] = mv or abs(f) > (0.35 if s.on.get(k) else 0.9)
            tr = max(-2.5, min(2.5, kp * f)) if s.on[k] else 0.0
            for h, b, sg in s.J[k]:
                w = sg * (s.p[k].v + tr)
                g = s.r.g[h]
                on = s.on[k]
                cmd.slider(g, "rotation-speed", min(abs(w) / 100.0, 1.2) if on else 0.0)
                if on:
                    cmd.key(g, "rightKey" if w > 0 else "leftKey")
        return ok


class Hoist:
    """six rope winches: heights are measured from the as-built position (0 = catch height)"""

    TAU = 2.0
    LEAD = 0.5
    TIP = 0.12
    tip0 = 0.0
    lead = 0.0
    dl = 0.0

    def __init__(s, rig, v=0.8, a=0.6):
        s.r = rig
        s.R = rig.extra["ropes"]
        s.p = Prof(0.0, v, a)
        s.t = None
        s.h = {}
        s.last = {}
        s.on = {}
        s.f = {}
        s.acc = {}
        s.L = {}
        s.l = {}
        s.m = {}
        s.pl = {}

    def height(s, d, b):
        """along the tower's own axis, so a swaying tower does not make the winches hunt"""
        c = "col_ne4"
        P = s.r.P
        R = Rot.from_quat(d[s.r.g[c]]["rotation"]) * Rot.from_matrix(P[c]["Rm"]).inv()
        q = R.inv().apply(np.array(d[s.r.g[b]]["position"]) - np.array(d[s.r.g[c]]["position"]))
        return float(q[1] - (P[b]["origin"][1] - P[c]["origin"][1]))

    arms = None

    def level(s, d):
        """how far the arm tips hang below their carriage"""
        return s.height(d, "cb0") - min(s.height(d, "ptn"), s.height(d, "pts"))

    def ff(s, w, dt):
        """contraction speed that keeps the arm level while it slews: the rope hangs from the tower, not from the hinge axis"""
        A, B, tb, n, op = s.R[w]
        if s.arms is None or n is None or dt <= 0:
            return 0.0
        H = s.r.P["hn0"]["origin"]
        q = (B[0] - H[0], B[1] - H[2])
        a = math.radians(s.arms.p[n].x - op)
        z = B[2] + s.p.x
        x = H[0] + q[0] * math.cos(a) - q[1] * math.sin(a)
        y = H[2] + q[0] * math.sin(a) + q[1] * math.cos(a)
        L = math.sqrt((A[2] - z) ** 2 + (x - A[0]) ** 2 + (y - A[1]) ** 2) + s.p.x
        v = 0.0 if w not in s.L else (s.L[w] - L) / dt
        s.L[w] = L
        return v

    def to(s, cmd, t, d, z):
        dt = 0.0 if s.t is None else min(0.2, t - s.t)
        s.t = t
        zc = s.height(d, "cb0")
        down = z < s.p.x - 0.02
        # the arms never run ahead of their carriage: hanging arm tips press its shoes against the rails, and then it does not follow at all
        ok = s.p.go(s.p.x if down and zc - s.p.x > 0.3 else z, dt) and s.p.x == z
        R = s.r
        want = s.LEAD if z < -0.5 else 0.0
        q = max(-0.5 * dt, min(0.5 * dt, want - s.lead))
        s.lead += q
        s.dl = q / dt if dt > 0 else 0.0
        # the ropes are springs and the load bounces on them at about 1 Hz: a winch that reacts to that drives it. So the ropes are paid out by feed forward
        # and trimmed only on the slow average; a winch cannot run slower than slider .3, slower speeds are made of short pulses
        for w, (A_, B_, b, n_, o_) in s.R.items():
            h = s.height(d, b)
            s.h[w] = h
            f = s.f.setdefault(w, h)
            s.f[w] = f = f + (h - f) * min(1.0, dt / s.TAU)
            # the ropes of the carriage run ahead when it goes down: the load must stay on the ropes of the arms. Once it leans on the shoes of the carriage they lock by friction
            want_ = (
                s.p.x
                - (s.lead if n_ is None else 0.0)
                + (max(s.tip0, s.TIP if s.lead > 0 else 0.0) if w[1] == "t" else 0.0)
            )
            e = want_ - f
            tr = 0.0
            if abs(e) > (0.04 if s.on.get(w) else 0.14):
                s.on[w] = True
                tr = max(-0.22, min(0.22, 0.3 * e))
            else:
                s.on[w] = False
            # give way to a rising rope force and take it back afterwards: this damps the bounce
            y = h - s.l.get(w, 0.0)
            m = s.m.get(w, y)
            s.m[w] = m = m + (y - m) * min(1.0, dt / 1.5)
            damp = max(-0.8, min(0.8, 2.5 * (y - m))) if abs(y - m) > 0.05 else 0.0
            if n_ is not None:
                # a sinking arm tilts its carriage until the shoes jam: never pay out rope to an arm that already hangs too low, and pull it up faster the lower it hangs
                damp = max(-0.3, min(0.3, damp))
                if h < want_ - 0.1:
                    damp = max(damp, 0.0)
                elif h > want_ + 0.1:
                    damp = min(damp, 0.0)
                if want_ - h > 0.35:
                    tr = max(tr, min(0.6, 0.22 + 0.8 * (want_ - h - 0.35)))
            if n_ is None and s.lead > 0:
                tr = damp = 0.0  # slack on purpose
            v = s.p.v + tr + damp + s.ff(w, dt) - (s.dl if n_ is None else 0.0)
            s.acc[w] = max(-0.25, min(0.25, s.acc.get(w, 0.0) + v * dt))
            vmin = 0.3 * 2.05
            run = 0.0
            pl = s.pl.get(w, 0.0) - dt
            # a key press of a single control step can fall between two frames of the game and is lost: a pulse lasts at least .12 s
            if abs(v) >= vmin:
                run = v
                s.acc[w] = 0.0
                pl = 0.0
            elif pl > 0.0 and s.last.get(w):
                run = math.copysign(vmin, s.last[w])
                s.acc[w] -= run * dt
            elif abs(s.acc[w]) >= vmin * 0.12 and dt > 0:
                run = math.copysign(vmin, s.acc[w])
                s.acc[w] -= run * dt
                pl = 0.12
            s.pl[w] = pl
            s.l[w] = s.l.get(w, 0.0) + run * dt
            s.last[w] = run
            g = R.g[w]
            cmd.slider(g, "slider", max(0.3, min(abs(run) / 2.05, 3.0)))
            if run:
                cmd.key(g, "ContractKey" if run > 0 else "UnwindKey")
        return ok


class Drive:
    """the transporter runs on the radial line at angle TH through the hinge axis; u = distance of the stand from the hand-over point"""

    def __init__(s, rig, XH, TH, R0, vmax=2.5):
        s.r = rig
        th = math.radians(TH)
        s.X = np.array([math.cos(th), 0, math.sin(th)])
        s.Y = np.array([-math.sin(th), 0, math.cos(th)])
        s.H = np.array([XH, 0, 0])
        s.R0 = R0
        s.p = None
        s.t = None
        s.vm = vmax

    def state(s, d):
        g = s.r.g["stand"]
        p = np.array(d[g]["position"]) - s.H
        f = (Rot.from_quat(d[g]["rotation"]) * Rot.from_matrix(s.r.P["stand"]["Rm"]).inv()).apply(s.X)
        s.u = float(p @ s.X) - s.R0
        s.v = float(p @ s.Y)
        s.yaw = math.degrees(math.atan2(f @ s.Y, f @ s.X))
        s.vel = float(np.array(d[g]["velocity"]) @ s.X)
        return s.u

    def to(s, cmd, t, d, u, gain=1.0):
        s.state(d)
        dt = 0.0 if s.t is None else min(0.2, t - s.t)
        s.t = t
        if s.p is None:
            s.p = Prof(s.u, s.vm, 0.8)
        ok = s.p.go(u, dt)
        vt = s.p.v + 1.2 * (s.p.x - s.u)
        go = max(-1, min(1, vt / 1.0))
        turn = -0.03 * s.yaw - 0.12 * s.v * go  # positive = to the left
        for i, sg in ((0, 1), (1, -1)):  # i=0 right hand side wheels
            v = vt + sg * turn * 2.0
            for j in range(4):
                g = s.r.g[f"w{i}{j}"]
                on = abs(v) > 0.06
                cmd.slider(g, "speed", min(abs(v) * s.K, 2.0) if on else 0.0)
                if on:
                    cmd.key(g, "ForwardKey" if ((v > 0) == (i == 0)) else "BackwardKey")
        e = abs(s.u - u)
        s.still = (getattr(s, "still", 0.0) + dt) if e < 0.9 and abs(s.vel) < 0.06 else 0.0
        # something in the way: the locks reach far enough to take the load a little off centre
        return ok and (e < 0.25 or s.still > 12.0)

    K = 0.35
    rev = False


class TowerSeq:
    """launch tower: arms open for launch, close around the returning booster, then hand it over to the transporter and get ready for the ship"""

    SEQ = ("hold", "drivein", "slew", "align", "lower", "open", "driveout", "back", "ready")

    def __init__(s, rig, XH, TH, ZLOW=-3.3, OUTA=(80, 50), ready=22.0, hold=3.0, ev=None):
        s.A = Arms(rig, v=5.0, a=1.2)
        s.H = Hoist(rig)
        s.H.arms = s.A
        s.D = Drive(rig, XH, TH, -XH)
        s.TH = TH
        s.Z = ZLOW
        s.OUT = OUTA
        s.rdy = ready
        s.hold = hold
        s.ph = "park"
        s.t0 = 0.0
        s.ev = ev or (lambda *a, **k: None)
        s.op = float(rig.extra.get("op", 45.0))
        s.uu = s.dth = 0.0
        s.av = []
        s.al = 0

    def go(s, t, ph):
        s.ph = ph
        s.t0 = t
        s.ev(t, "tower_" + ph)

    def closed(s):
        return s.ph == "close" and max(abs(sum(q) / 2) for q in s.A.q.values()) < 2.5

    def step(s, cmd, t, d, hp=None, off=9.0, caught=False, down=True):
        if s.ph == "hold" and not down:
            s.tdn = t
        q = t - s.t0
        i = s.SEQ.index(s.ph) if s.ph in s.SEQ else -1
        af = lambda n: i >= s.SEQ.index(n)
        if s.ph == "park" and hp is not None and hp < 11:
            s.A.p["n"].vm = s.A.p["s"].vm = 14.0
            s.A.p["n"].a = s.A.p["s"].a = 14.0
            s.go(t, "track")
        if s.ph == "track" and hp < 2.6 and off < 0.9:
            s.A.p["n"].vm = s.A.p["s"].vm = 9.0
            s.go(t, "close")
        if s.ph == "close" and caught:
            s.A.p["n"].vm = s.A.p["s"].vm = 5.0
            s.A.p["n"].a = s.A.p["s"].a = 1.2
            s.go(t, "hold")
        an = dict(park=(s.op, -s.op), track=(14.0, -14.0), close=(0.0, 0.0)).get(s.ph, (0.0, 0.0))
        if af("slew"):
            an = (s.TH + s.dth,) * 2
        if s.ph == "align":
            # the pins never land exactly in the middle: look where the booster really hangs, turn the arms and drive the transporter until both agree
            p = np.array(d[s.D.r.g["b0"]]["position"]) * 0.8 + np.array(d[s.D.r.g["b9"]]["position"]) * 0.2 - s.D.H
            s.av.append((float(p @ s.D.X) - s.D.R0, math.degrees(math.atan2(float(p @ s.D.Y), float(p @ s.D.X)))))
            if q > 4 and not s.al:
                s.al = 1
                m = np.mean(s.av, 0)
                s.uu = float(np.clip(m[0] - 0.9, -0.6, 2.8))
                s.dth = float(np.clip(math.degrees(math.atan2(s.D.v, s.D.R0 + s.uu)) - m[1], -9, 9))
                s.ev(t, "tower_offset", u=round(s.uu, 2), turn=round(s.dth, 1))
        if af("open"):
            an = s.OUT
        if af("back"):
            an = (s.rdy, -s.rdy)
        # rails slope towards the tower while they carry the booster: its pins must not walk out to the arm tips
        s.H.tip0 = 0.22 if i >= 0 and not af("open") else 0.0
        z = s.Z if af("lower") and not af("back") else 0.0
        u = 20.0 if (not af("drivein") or af("driveout")) else s.uu
        # the load stands 24 units high on a short wheel base: pull away gently
        if s.ph == "driveout" and s.D.p is not None:
            s.D.p.vm = 1.4
            s.D.p.a = 0.16
        if s.ph == "lower" and s.H.h:
            # a shoe can catch on its rail: the ropes go slack while the carriage stays up. Wind them in again, lift a little and try once more
            lag = s.H.height(d, "cb0") - s.H.p.x
            J = s.__dict__.setdefault("jam", dict(n=0, till=-9.0, z=0.0))
            # the booster stands on the transporter and is locked to it: lifting now would lift both
            seat = d[s.D.r.g["b0"]]["position"][1] - d[s.D.r.g["stand"]]["position"][1] < 2.25
            if t > J["till"] and lag > 0.28 and not seat and q - J.get("ok", 0.0) > 5.0 and J["n"] < 3:
                J.update(n=J["n"] + 1, till=t + 3.2, z=max(s.H.h.values()) + 0.25)
                s.ev(t, "tower_unjam")
            if lag < 0.28:
                J["ok"] = q
            if t < J["till"]:
                z = J["z"]
            # last look before the booster sits down: if its foot hangs beside the stand on average, wait and turn the arms and move the transporter under it
            b = np.array(d[s.D.r.g["b0"]]["position"]) - np.array(d[s.D.r.g["stand"]]["position"])
            gap = b[1]
            e = np.array([b @ s.D.X, b @ s.D.Y])
            F = s.__dict__.setdefault("foot", dict(e=e, t=t, n=0, till=-9.0, z=0.0))
            F["e"] = F["e"] + (e - F["e"]) * min(1.0, (t - F["t"]) / 1.5)
            F["t"] = t
            if 2.45 < gap < 3.1 and t > F["till"] and F["n"] < 3 and math.hypot(*F["e"]) > 0.6:
                F.update(n=F["n"] + 1, till=t + 4.5, z=s.H.p.x)
                s.uu = float(np.clip(s.uu + F["e"][0], -1.2, 2.8))
                s.dth = float(np.clip(s.dth - math.degrees(F["e"][1] / s.D.R0), -14, 14))
                s.ev(
                    t, "tower_reseat", off=[round(float(v), 2) for v in F["e"]], u=round(s.uu, 2), turn=round(s.dth, 1)
                )
            if t < F["till"] and t >= J["till"]:
                z = F["z"]
        s.H.p.vm = 0.45 if s.ph == "lower" else 0.8
        ok = [
            s.A.to(cmd, t, d, *an),
            s.H.to(cmd, t, d, z),
            (s.D.to(cmd, t, d, u) if af("drivein") else s.D.state(d) or True),
        ]
        if (
            i >= 0
            and s.ph != "ready"
            and (
                q > s.hold and t - getattr(s, "tdn", -9.0) > 4.0
                if s.ph == "hold"
                else all(ok)
                and q > (8 if s.ph == "align" else 3)
                and not (s.ph == "align" and q < 20 and s.H.level(d) > 0.3)
                and not (s.ph == "lower" and z != s.Z)
            )
        ):
            s.go(t, s.SEQ[i + 1])
