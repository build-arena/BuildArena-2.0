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
    DB = 0.14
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
        s.wait = {}
        s.todo = {}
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
        # The ropes are springs: the load bounces on them at about 1 Hz and sways with the tower in 4 to 6 s. Left alone both die out within 6 s, but winches that
        # answer to them keep them going until the tower breaks. So the ropes are paid out by feed forward and trimmed only on a slow average. While nothing is meant
        # to move, one trim is followed by a pause. A winch cannot run slower than slider .3, slower speeds are made of short pulses
        mv = s.p.v != 0 or (s.arms is not None and any(q.v != 0 for q in s.arms.p.values()))
        for w, (A_, B_, b, n_, o_) in s.R.items():
            h = s.height(d, b)
            s.h[w] = h
            f = s.f.setdefault(w, h)
            s.f[w] = f = f + (h - f) * min(1.0, dt / (s.TAU if mv else 4.0))
            # the ropes of the carriage run ahead when it goes down: the load must stay on the ropes of the arms. Once it leans on the shoes of the carriage they lock by friction
            want_ = (
                s.p.x
                - (s.lead if n_ is None else 0.0)
                + (max(s.tip0, s.TIP if s.lead > 0 else 0.0) if w[1] == "t" else 0.0)
            )
            e = want_ - f
            tr = 0.0
            lim = s.DB if n_ is not None else 0.14
            if mv:
                s.on[w] = abs(e) > (0.04 if s.on.get(w) else 0.14)
                s.todo[w] = 0.0
                s.wait[w] = t + 6.0
                if s.on[w]:
                    tr = max(-0.22, min(0.22, 0.3 * e))
            else:
                # at rest: measure for 8 s, make up the measured error once, measure again
                s.on[w] = False
                if t > s.wait.get(w, 0.0):
                    s.wait[w] = t + 8.0
                    if abs(e) > lim:
                        s.todo[w] = max(-0.35, min(0.35, e))
                        s.f[w] = want_
                q = s.todo.get(w, 0.0)
                if abs(q) > 0.03:
                    tr = math.copysign(0.1, q)
                    s.todo[w] = q - tr * dt
            if n_ is not None:
                # a sinking arm tilts its carriage until the shoes jam: never pay out rope to an arm that already hangs too low, and pull it up faster the lower it hangs
                if want_ - h > 0.35:
                    tr = max(tr, min(0.6, 0.22 + 0.8 * (want_ - h - 0.35)))
            if n_ is None and s.lead > 0:
                tr = 0.0  # slack on purpose
            v = s.p.v + tr + s.ff(w, dt) - (s.dl if n_ is None else 0.0)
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
        # positive = to the left
        turn = max(-0.6, min(0.6, -0.05 * s.yaw - 0.35 * s.v * go))
        for i, sg in ((0, 1), (1, -1)):  # i=0 right hand side wheels
            v = vt + sg * turn * 2.0
            for j in range(4):
                g = s.r.g[f"w{i}{j}"]
                on = abs(v) > 0.06
                cmd.slider(g, "speed", min(abs(v) * s.K, 2.0) if on else 0.0)
                if on:
                    cmd.key(g, "ForwardKey" if ((v > 0) == (i == 0)) else "BackwardKey")
        # at rest means that the place does not change. The speed is no measure: wheels that push against an obstacle make the transporter tremble
        if abs(s.u - getattr(s, "u0", 9e9)) > 0.12:
            s.u0 = s.u
            s.still = 0.0
        e = abs(s.u - u)
        s.still = s.still + dt if e < 0.9 and ok else 0.0
        # something in the way: the locks reach far enough to take the load a little off centre
        return ok and (e < 0.25 or s.still > 12.0)

    K = 0.35
    rev = False


class Umbilical:
    """ship umbilical arm: folds up between the two carriage ropes before the engines start and stays up"""

    UP = 74.0
    SG = 1

    def __init__(s, rig):
        s.r = rig
        s.p = Prof(0.0, 26.0, 20.0)
        s.t = None
        s.el = 0.0

    def state(s, d):
        """elevation of the arm in degrees, measured from its built position and against the tower column"""
        P = s.r.P
        c = "col_ne5"
        R = (Rot.from_quat(d[s.r.g[c]]["rotation"]) * Rot.from_matrix(P[c]["Rm"]).inv()).inv()
        q = R.apply(np.array(d[s.r.g["qdp"]]["position"]) - np.array(d[s.r.g["qdr"]]["position"]))
        o = P["qdp"]["origin"] - P["qdr"]["origin"]
        s.el = (math.degrees(math.atan2(q[1], q[0]) - math.atan2(o[1], o[0])) + 180.0) % 360.0 - 180.0
        return s.el

    def to(s, cmd, t, d, x):
        dt = 0.0 if s.t is None else min(0.2, t - s.t)
        s.t = t
        el = s.state(d)
        ok = s.p.go(x, dt)
        e = s.p.x - el
        g = s.r.g["qdh"]
        s.on = x > 0.0 and (not ok or abs(e) > (1.0 if getattr(s, "on", False) else 4.0))
        w = s.p.v + max(-8.0, min(8.0, 1.2 * e)) if s.on else 0.0
        cmd.slider(g, "rotation-speed", min(abs(w) / 100.0, 1.2))
        if s.on:
            cmd.key(g, "rightKey" if w * s.SG > 0 else "leftKey")
        return ok and abs(e) < 4.0


class TowerSeq:
    """launch tower: arms open for launch, close around the returning booster, then hand it over to the transporter and get ready for the ship"""

    SEQ = ("hold", "drivein", "slew", "align", "lower", "open", "driveout", "back", "ready")

    def __init__(s, rig, XH, TH, ZLOW=-3.3, OUTA=(82, 48), ready=45.0, hold=3.0, ev=None):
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

    Q = None
    tq = 1.0
    qs = 0
    # the booster waits here, well away from the tower, while the ship comes in
    PARK = 60.0
    pk = 0

    def fast(s, v, a):
        for p in s.A.p.values():
            p.vm = v
            p.a = a

    def umbilical(s, cmd, t, d):
        if s.Q is None:
            s.Q = Umbilical(s.A.r)
        go = t >= s.tq
        ok = s.Q.to(cmd, t, d, s.Q.UP if go else 0.0)
        if go and s.qs == 0:
            s.qs = 1
            s.ev(t, "umbilical_away")
        if go and ok and s.qs == 1:
            s.qs = 2
            s.ev(t, "umbilical_up", el=round(s.Q.el, 1))

    # The north arm meets the tower columns at 86 degrees and would tear off its guide rail. At this limit the pins still pass the end stops with a gap of .3
    # when the booster stands .8 off the middle (outclr.py)
    NMAX = 83.5
    TMAX = 6.5
    # each arm stays this far open while it carries the booster. Fully closed, the arms leave .1 to .3 beside the steel skin, and a swaying booster scrapes its plates off;
    # the pins still lie on the whole width of the rails
    GAP = 2.0

    def closed(s):
        return (
            s.ph in ("close", "close2")
            and max(abs(sum(q) / 2 - g) for q, g in ((s.A.q["n"], s.GAP), (s.A.q["s"], -s.GAP))) < 2.5
        )

    def step(s, cmd, t, d, hp=None, off=9.0, caught=False, down=True):
        if s.ph == "hold" and not down:
            s.tdn = t
        if "qdh" in s.A.r.P:
            s.umbilical(cmd, t, d)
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
        # second catch: the ship. It stays on the arms
        # (the tiles make the ship a little thicker than the booster)
        if s.ph == "ready" and hp is not None and hp < 11:
            s.GAP = 3.0
            s.fast(14.0, 14.0)
            s.go(t, "track2")
        if s.ph == "track2" and hp < 2.6 and off < 0.9:
            s.fast(9.0, 14.0)
            s.go(t, "close2")
        if s.ph == "close2" and caught:
            s.fast(5.0, 1.2)
            s.go(t, "hold2")
        if s.ph[-1] == "2":
            i = -1
        an = dict(park=(s.op, -s.op), track=(14.0, -14.0), track2=(14.0, -14.0)).get(s.ph, (s.GAP, -s.GAP))
        if af("slew"):
            an = (s.TH + s.dth + s.GAP, s.TH + s.dth - s.GAP)
        if s.ph == "align":
            # the pins never land exactly in the middle: look where the booster really hangs, turn the arms and drive the transporter until both agree
            # but first bring both arm tips to the same height: .1 between them moves the foot of the booster by .5, and arms that turn too far after it tear the ropes of the south arm
            H = s.H
            V = s.__dict__.setdefault("lev", dict(t=None, m=None, d=None, l=t))
            x = H.height(d, "ptn") - H.height(d, "pts")
            V["d"] = x if V["d"] is None else V["d"] + (x - V["d"]) * min(1.0, (t - V["l"]) / 1.5)
            V["l"] = t
            if V["t"] is None and (q > 4 if V["m"] is None else t > V["m"]):
                if V["m"] is not None and abs(V["d"]) < 0.09 or q > 26:
                    V["t"] = t
                    s.ev(t, "tower_level", tips=round(V["d"], 2))
                else:
                    V["m"] = t + 5.0
                    H.wait.update({w: t - 0.01 for w in H.wait})
            p = np.array(d[s.D.r.g["b0"]]["position"]) * 0.8 + np.array(d[s.D.r.g["b9"]]["position"]) * 0.2 - s.D.H
            ql = t - V["t"] if V["t"] is not None else 0.0
            if ql > 1:
                s.av.append((float(p @ s.D.X) - s.D.R0, math.degrees(math.atan2(float(p @ s.D.Y), float(p @ s.D.X)))))
            if ql > 6.6 and not s.al:
                s.al = 1
                m = np.mean(s.av, 0)
                s.uu = float(np.clip(m[0] - 0.9, -0.6, 2.8))
                s.dth = float(np.clip(math.degrees(math.atan2(s.D.v, s.D.R0 + s.uu)) - m[1], -9, s.TMAX))
                s.ev(t, "tower_offset", u=round(s.uu, 2), turn=round(s.dth, 1))
        if af("open"):
            # the pins lie anywhere across the 1.2 wide rails, so the booster may stand close to one arm, and the stop at the tip of that arm then holds its pin
            # when the transporter pulls away. Look where the booster stands between the arms and turn both until it stands in the middle
            C = s.__dict__.setdefault("mid", dict(sh=0.0, m=None, n=0, t=t, ok=False))
            if s.ph == "open":
                P = lambda b: np.array(d[s.D.r.g[b]]["position"]) - s.D.H
                a, b = P("b0"), P("b9")
                w = (P("ptn")[1] + P("pts")[1]) / 2
                f = (w - a[1]) / (b[1] - a[1])
                m = float((a + (b - a) * f) @ s.D.Y - (P("ptn") + P("pts")) @ s.D.Y / 2)
                C["m"] = m if C["m"] is None else C["m"] + (m - C["m"]) * min(1.0, 0.04 / 1.0)
                moving = any(v.v != 0 for v in s.A.p.values())
                if moving:
                    C["t"] = t
                elif q > 4 and t - C["t"] > 2.5 and not C["ok"]:
                    if abs(C["m"]) < 0.25 or C["n"] >= 3 or (C["m"] > 0 and s.OUT[0] + C["sh"] >= s.NMAX):
                        C["ok"] = True
                        s.ev(t, "tower_clear", off=round(C["m"], 2), turn=round(C["sh"], 1))
                    else:
                        C.update(n=C["n"] + 1, t=t, sh=float(np.clip(C["sh"] + math.degrees(C["m"] / 5.9), -10, 8)))
            an = (min(s.NMAX, s.OUT[0] + C["sh"]), s.OUT[1] + C["sh"])
        if af("back"):
            an = (s.rdy, -s.rdy)
        # rails slope towards the tower while they carry the booster: its pins must not walk out to the arm tips
        s.H.tip0 = 0.22 if (i >= 0 and not af("open")) or s.ph == "hold2" else 0.0
        z = s.Z if af("lower") and not af("back") else 0.0
        u = s.PARK if af("back") or s.ph[-1] == "2" else 20.0 if (not af("drivein") or af("driveout")) else s.uu
        # the load stands 24 units high on a short wheel base: pull away gently
        if s.ph == "driveout" and s.D.p is not None:
            s.D.p.vm = 1.4
            s.D.p.a = 0.16
        if s.ph == "lower" and s.H.h:
            # a shoe can catch on its rail: the ropes go slack while the carriage stays up. Wind them in again, lift a little and try once more
            lag = s.H.height(d, "cb0") - s.H.p.x
            J = s.__dict__.setdefault("jam", dict(n=0, till=-9.0, z=0.0))
            # the booster stands on the transporter and is locked to it: lifting now would lift both
            seat = d[s.D.r.g["b0"]]["position"][1] - d[s.D.r.g["stand"]]["position"][1] < 2.70
            if t > J["till"] and lag > 0.28 and not seat and q - J.get("ok", 0.0) > 5.0 and J["n"] < 3:
                J.update(n=J["n"] + 1, till=t + 3.2, z=max(s.H.h.values()) + 0.25)
                s.ev(t, "tower_unjam")
            if lag < 0.28:
                J["ok"] = q
            if t < J["till"]:
                z = J["z"]
            # last look before the booster sits down. It hangs like a pendulum of 5.6 s and its foot also moves by .5 when one arm is .1 higher than the other. So stop
            # well above the locks of the stand, average over whole swings, and turn the arms slowly until the foot hangs over the stand. Closer to the stand
            # the locks already hold the foot, and turning the arms then makes the whole load swing
            b = np.array(d[s.D.r.g["b0"]]["position"]) - np.array(d[s.D.r.g["stand"]]["position"])
            F = s.__dict__.setdefault("foot", dict(z=None, ok=False, n=0, t=t, L=[]))
            if F["z"] is None and b[1] < 4.20:
                F.update(z=s.H.p.x, t=t + 1.5, L=[])
            if F["z"] is not None and not F["ok"] and t >= J["till"]:
                z = F["z"]
                if t > F["t"]:
                    F["L"].append((float(b @ s.D.X), float(b @ s.D.Y)))
                if t > F["t"] + 5.6:
                    # it is never let down beside the stand, it stays on the arms instead
                    e = np.mean(F["L"], 0)
                    if math.hypot(*e) < 0.35 or F["n"] >= 3 and math.hypot(*e) < 0.9:
                        F["ok"] = True
                        s.ev(t, "tower_seat", off=[round(float(v), 2) for v in e])
                    else:
                        F.update(n=F["n"] + 1, t=t + 4.0, L=[])
                        s.uu = float(np.clip(s.uu + e[0], -1.2, 2.8))
                        s.dth = float(np.clip(s.dth - math.degrees(e[1] / s.D.R0), -14, s.TMAX))
                        s.ev(
                            t,
                            "tower_reseat",
                            off=[round(float(v), 2) for v in e],
                            u=round(s.uu, 2),
                            turn=round(s.dth, 1),
                        )
                    for v in s.A.p.values():
                        v.vm = 2.0
                        v.a = 0.5
        s.H.p.vm = 0.45 if s.ph == "lower" else 0.8
        s.H.DB = 0.07 if s.ph in ("align", "lower") else 0.14
        if af("open") and not af("driveout"):
            for v in s.A.p.values():
                v.vm = 5.0
                v.a = 1.2
        ok = [
            s.A.to(cmd, t, d, *an),
            s.H.to(cmd, t, d, z),
            (s.D.to(cmd, t, d, u) if af("drivein") or s.ph[-1] == "2" else s.D.state(d) or True),
        ]
        if u == s.PARK:
            if ok[2] and not s.pk:
                s.pk = 1
                s.ev(t, "booster_parked", u=round(s.D.u, 1))
            # the arms get ready for the ship while the transporter still drives
            ok[2] = True
        if (
            i >= 0
            and s.ph != "ready"
            and (
                q > s.hold and t - getattr(s, "tdn", -9.0) > 4.0
                if s.ph == "hold"
                else all(ok)
                and q > (10 if s.ph == "align" else 3)
                and not (s.ph == "align" and (not s.al or t - s.lev["t"] < 10.0 or q < 20 and s.H.level(d) > 0.3))
                and not (s.ph == "lower" and z != s.Z)
                and not (s.ph == "open" and not s.mid["ok"])
            )
        ):
            s.go(t, s.SEQ[i + 1])
