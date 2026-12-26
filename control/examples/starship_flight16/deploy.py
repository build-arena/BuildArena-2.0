"""Starlink deployment: door, elevator rack, layer by layer ejection, wings, phasing into an evenly spaced train, final attitude."""

import math

import numpy as np
from scipy.spatial.transform import Rotation as Rot

from dispenser import Dispenser, PITCH
from rig import CENTER, GM, unit
from satellite import Sat, states


class Deploy:
    """ref(t) -> (centre of the reference point, velocity, up, along-track): slot n sits `lead+gap*rank` ahead of it on the same circular orbit"""

    def __init__(s, rig, ev, gap=10.0, lead=30.0, vmax=7.0, amax=4.5, ref="f1"):
        s.r = rig
        s.ev = ev
        s.D = Dispenser(rig, ref)
        s.S = {n: Sat(rig, n) for n in range(24) if f"q{n:02d}_bus" in rig.g}
        s.gap = gap
        s.lead = lead
        s.vmax = vmax
        s.amax = amax
        # middle of the door slot
        s.ph = "closed"
        s.t0 = None
        s.lay = 0
        s.te = 0.0
        s.rel = {}
        s.mode = {}
        s.log = {}
        s.R0 = {}
        s.done = False
        s.o = None
        s.tl = 0.0
        s.ek = None
        s.y0 = {}
        s.oy = {}
        s.stuck = set()
        s.dy = 0.10

    def orbit(s, t):
        """reference orbit frozen when the door opens"""
        a = s.o["w"] * (t - s.o["t"])
        u = math.cos(a) * s.o["u"] + math.sin(a) * s.o["e"]
        e = -math.sin(a) * s.o["u"] + math.cos(a) * s.o["e"]
        return u, e

    def slot(s, t, n):
        r = s.o["r"]
        b = (s.lead + s.gap * (len(s.S) - 1 - n)) / r
        u, e = s.orbit(t)
        uu = math.cos(b) * u + math.sin(b) * e
        ee = -math.sin(b) * u + math.cos(b) * e
        return CENTER + r * uu, r * s.o["w"] * ee, uu, ee

    def out(s, d, n):
        Rf = s.D.Rb(d, s.D.ref)
        b = f"q{n:02d}_bus"
        g = s.r.g
        return Rf.inv().apply(np.array(d[g[b]]["position"]) - np.array(d[g[s.D.ref]]["position"])) - (
            s.r.P[b]["origin"] - s.r.P[s.D.ref]["origin"]
        )

    def loc(s, d, n):
        """displacement and velocity of satellite n since launch, seen from the door frame (the tanks flex, the door post does not move against the slot)"""
        g = s.r.g
        q = d.get(g.get("doorpost")) if "doorpost" in g else None
        if q is None:
            return s.out(d, n), np.zeros(3), s.D.Rb(d, s.D.ref), np.zeros(3)
        b = f"q{n:02d}_bus"
        e = d[g[b]]
        R = s.D.Rb(d, "doorpost")
        r = np.array(e["position"]) - np.array(q["position"])
        w = np.array(q["angular_velocity"])
        v = np.array(e["velocity"]) - np.array(q["velocity"]) - np.cross(w, r)
        return R.inv().apply(r) - (s.r.P[b]["origin"] - s.r.P["doorpost"]["origin"]), R.inv().apply(v), R, w

    def step(s, cmd, t, d, ship):
        if s.t0 is None:
            # (the round orbit with the same period: the ship does not drift away from it)
            u = ship["up"]
            e = unit(ship["vh"])
            r = 1 / (2 / ship["r"] - float(ship["vel"] @ ship["vel"]) / GM)
            s.o = dict(t=t, r=r, u=u, e=e, w=math.sqrt(GM / r) / r, n=np.cross(u, e))
            s.t0 = t
            s.te = t
            s.ev(t, "door_open")
        q = t - s.t0
        s.D.measure(d)
        s.D.unlock(cmd) if q < 2 else None
        s.D.door_to(cmd, 90.0 if not s.done else 0.0)
        if q > 1.5 and not s.done:
            ok = s.D.lift(cmd, min(s.lay, 7) * PITCH + s.dy, t)
            still = s.D.settle(t)
            if s.ph == "closed" and ok and t - s.te > 0.5 and s.D.door > 60 and s.lay < 8:
                s.ph = "ej"
                s.te = s.tl = t
                s.ev(t, f"eject_layer_{s.lay+1}")
            if s.ph == "ej":
                # one at a time: wait until the rack hangs still and the previous satellite has left the bay
                L = [n for n in range(3 * s.lay, 3 * s.lay + 3) if n in s.S]
                W = [n for n in (L[1:2] + L[:1] + L[2:]) if n not in s.rel]
                X = [(s.loc(d, n)[0], n) for n in s.rel if t - s.rel[n] < 60]
                busy = [n for o, n in X if -o[2] < 2.7 and np.linalg.norm(o[:2] - [0, s.y0[n]]) < 3.2]
                if W and (not busy or t - s.tl > 14.0) and (still > 0.35 or t - s.tl > 9.0) and t - s.tl > 0.5:
                    s.D.eject(cmd, W[0])
                    s.rel[W[0]] = t
                    s.y0[W[0]] = s.lay * PITCH + s.dy
                    s.tl = t
                    s.ek = W[0]
                elif s.ek is not None and t - s.tl < 0.25:
                    s.D.eject(cmd, s.ek)
                if not W and (min([-s.out(d, n)[2] for n in L] or [9]) > 2.4 or t - s.tl > 7):
                    s.ph = "closed"
                    s.te = t
                    s.lay += 1
                    s.ek = None
            if s.lay == 8:
                s.done = True
                s.ev(t, "all_deployed")
                s.td = t
        elif s.done:
            s.D.lift(cmd, 7 * PITCH + s.dy, t)
        # the slower the control loop runs, the softer the satellites are steered
        dt = t - getattr(s, "tp", t)
        s.tp = t
        s.dt = getattr(s, "dt", 0.06) + 0.1 * (min(dt, 0.3) - getattr(s, "dt", 0.06))
        s.wn = float(np.clip(0.13 / max(s.dt, 0.02), 0.8, 2.0))
        cnt = {}
        s.now = states([S for n, S in s.S.items() if n in s.rel], d)
        for n, S in s.S.items():
            if n in s.rel and t - s.rel[n] > 0.12:
                m = s.one(cmd, t, d, n, S)
                cnt[m] = cnt.get(m, 0) + 1
        s.log = dict(
            out=[
                round(float(-s.out(d, n)[2]), 1)
                for n in range(3 * max(0, s.lay - 1), min(24, 3 * s.lay + 3))
                if n in s.S and n in s.rel
            ],
            ph=s.ph,
            lay=s.lay,
            door=round(s.D.door),
            h=round(s.D.h, 2),
            err=round(getattr(s.D, "err", 0), 2),
            tilt=round(s.D.tilt, 1),
            **cnt,
        )
        if (
            s.S
            and sum(
                1
                for n_, q_ in s.S.items()
                if s.mode.get(n_) == "hold" and getattr(q_, "err", 99) < 6 and getattr(q_, "set", False)
            )
            == len(s.S)
            and "fin" not in s.__dict__
        ):
            s.fin = t
            s.ev(t, "constellation_ready")

    def one(s, cmd, t, d, n, S):
        st = s.now.get(S) or S.state(d)
        q = t - s.rel[n]
        m = s.mode.get(n, "free")
        P, V, u, e = s.slot(t, n)
        wo = s.o["w"] * np.cross(u, e)
        if m == "free":
            o, vo, Rf, wf = s.loc(d, n)
            # fly it out through the door: same attitude as the ship, at the height of the slot
            if -o[2] < 2.9 and q < 6.0:
                s.R0[n] = Rf
                S.control(
                    cmd,
                    st,
                    Rf,
                    wd=wf,
                    wn=1.6,
                    push=float(np.clip(-3.0 * (float(o[1]) - s.y0[n]) - 3.0 * float(vo[1]), -1.5, 1.5)),
                    amax=2.0,
                )
            else:
                s.R0.setdefault(n, st["R"])
                S.control(cmd, st, s.R0[n], wn=1.2)
            if q > 3.2:
                m = "unfold"
        x = P - st["com"]
        v = V - st["vel"]
        S.x = x
        S.v = v
        S.dist = float(np.linalg.norm(x))
        if q > 3.2:
            S.wing_to(cmd, st, 90.0, rate=30.0)
        if m == "unfold":
            S.control(cmd, st, s.R0[n], wn=1.0)
            if q > 7.0:
                m = "phase"
        # orbit normal; the final frame: bus normal up, long side along the track, wings across it
        N_ = np.cross(u, e)
        if m == "phase":
            # two impulse transfer with the Clohessy-Wiltshire equations: aim the bus normal, burn, coast, aim, brake onto the slot
            w = s.o["w"]
            r = s.o["r"]
            rel = st["com"] - CENTER
            R = float(np.linalg.norm(rel))
            ul = rel - (rel @ N_) * N_
            ul = ul / np.linalg.norm(ul)
            el = np.cross(N_, ul) * -1.0
            el = el if el @ e > 0 else -el
            x0 = R - r
            y0 = r * math.atan2(float(ul @ e), float(ul @ u))
            z0 = float(rel @ N_)
            vx = float(st["vel"] @ ul)
            vy = r * (float(st["vel"] @ el) / R - w)
            vz = float(st["vel"] @ N_)
            V3 = np.array([vx, vy, vz])
            vn = float(np.linalg.norm(V3))
            sp = float(np.linalg.norm([x0, y0, z0]))
            L = S.__dict__.get("leg")
            if L is None:
                T = float(np.clip(5.0 + sp / s.vmax, 6.5, 34.0))
                L = S.leg = dict(ta=t + T, ph="b1")
                S.burn = None
            tg = L["ta"] - t
            tb = vn / (2 * s.amax)
            if L["ph"] in ("b1", "coast") and tg < tb + 2.2:
                L["ph"] = "b2"
                S.burn = None
            if L["ph"] == "b2":
                dv = -V3
            else:
                a_ = w * tg
                c_, s_ = math.cos(a_), math.sin(a_)
                A = np.array([[s_ / w, 2 / w * (1 - c_)], [-2 / w * (1 - c_), (4 * s_ - 3 * a_) / w]])
                b = -np.array([(4 - 3 * c_) * x0, 6 * (s_ - a_) * x0 + y0])
                q2 = np.linalg.solve(A, b)
                dv = np.array([q2[0], q2[1], -c_ * z0 * w / s_]) - V3
            dv = dv[0] * ul + dv[1] * el + dv[2] * N_
            dn = float(np.linalg.norm(dv))
            y = st["R"].apply([0, 1, 0])
            B = S.__dict__.get("burn")
            push = 0.0
            go = (
                L["ph"] == "b1"
                or (L["ph"] == "b2" and tg < tb + 0.1)
                or (L["ph"] == "coast" and dn > 0.10 + 0.025 * tg)
            )
            if B is None and dn > 0.02:
                S.aim = (1.0 if dv @ y >= 0 else -1.0) * dv / dn
            Y = B if B is not None else S.__dict__.get("aim", y)
            X = -N_ if abs(N_ @ Y) < 0.8 else st["R"].apply([1, 0, 0])
            X = unit(X - (X @ Y) * Y)
            Rd = Rot.from_matrix(np.stack([X, Y, np.cross(X, Y)], 1))
            if B is None and go and dn > 0.03 and float(y @ Y) > (0.985 if dn > 2 else 0.997):
                S.burn = B = S.aim.copy()
                S.bs = 1.0 if dv @ B > 0 else -1.0
            if B is not None:
                par = float(dv @ B)
                push = float(np.clip(1.8 * par, -s.amax, s.amax))
                per = float(np.linalg.norm(dv - par * B))
                if par * S.bs < 0.012 or per > max(0.3 * abs(par), 0.12):
                    S.burn = None
                    push = 0.0
            if S.burn is None and go:
                if L["ph"] == "b1" and dn < 0.06 + 0.012 * tg:
                    L["ph"] = "coast"
                elif L["ph"] == "b2" and (dn < 0.035 or (tg < -3.0 and dn < 0.12) or tg < -6.0):
                    S.leg = None
                    # there is no radial speed now: the right moment for the last burn
                    if sp < 2.0 and abs(z0) < 0.6 and dn < 0.1:
                        m = "trim"
                        S.nt += 1
                        S.tr = None
            if (
                m == "phase"
                and L["ph"] != "b1"
                and S.burn is None
                and abs(y0) < 0.8
                and abs(x0) < 0.8
                and abs(z0) < 0.4
                and vn < 0.1
                and abs(vz) < 0.04
            ):
                S.leg = None
                m = "trim"
                S.nt += 1
                S.tr = None
            if t - s.rel[n] < 60 or n in s.stuck:
                o = s.loc(d, n)[0]
                near = -o[2] < 3.2 and np.linalg.norm(o[:2]) < 5
                if near:
                    push = 0.0
                    s.stuck.add(n)
                else:
                    s.stuck.discard(n)
            S.dn = dn
            S.vn = vn
            S.xyz = [round(q, 1) for q in (x0, y0, z0, vx, vy, vz)]
            S.sp = sp
            S.control(cmd, st, Rd, push=push, wn=s.wn, wmax=0.65 * s.wn, amax=1.3 * s.wn)
            if m == "trim" and n in (0, 12, 23):
                s.ev(t, f"slot_{n:02d}")
        elif m == "hold":
            # final attitude (bus normal up). The thrusters can now only push radially, which is enough: a radial speed x' changes the along-track speed by -2w x
            w = s.o["w"]
            r = s.o["r"]
            rel = st["com"] - CENTER
            R = float(np.linalg.norm(rel))
            ul = rel / R
            el = np.cross(ul, N_) * 1.0
            el = el if el @ e > 0 else -el
            x0 = R - r
            y0 = r * math.atan2(float(ul @ e), float(ul @ u))
            vx = float(st["vel"] @ ul)
            vy = r * (float(st["vel"] @ el) / R - w)
            xd = float(np.clip((0.04 * y0 + 0.4 * vy) / (2 * w), -0.7, 0.7))
            au = float(np.clip(1.0 * (xd - vx) - 3 * w * w * x0 - 2 * w * vy, -0.5, 0.5))
            al = float(st["R"].apply([0, 1, 0]) @ u)
            # An error C of the angular momentum (written as a speed along the track) must be gone as well: otherwise the slot can only be kept with constant thrust, and the
            # satellites part as soon as the thrusters stop. The last burn (mode "trim") takes it out; here a lean of up to one degree lets the radial push take the rest
            C = float(R * (st["vel"] @ el) - r * r * w) / r
            S.C = C
            S.tl += 0.2 * (float(np.clip(-1.5 * C / au, -0.017, 0.017) if abs(au) > 0.02 else 0.0) - S.tl)
            Yh = unit(u + S.tl * e)
            S.sp = S.dist
            S.control(
                cmd,
                st,
                Rot.from_matrix(np.stack([-N_, Yh, np.cross(-N_, Yh)], 1)),
                wd=wo,
                wn=0.9,
                push=au * float(np.clip((1.4 - S.err) / 0.8, 0, 1)) if S.err < 1.4 and abs(au) > 0.004 else 0.0,
                fy=0.6,
            )
            ok = S.err < 2 and t - S.th > 2.5
            # near both poles of the planet the speed dips by 0.01 for half a second and comes back by itself: only an error that lasts counts
            if abs(C) < 0.008:
                S.tc = t
            S.set = ok and abs(y0) < 0.6 and (t - S.tc < 1.5 or S.nt >= 6)
            if ok and t - S.tc > 1.5 and abs(vx) < 0.15 and abs(y0) < 1.0 and S.nt < 6:
                m = "trim"
                S.nt += 1
                S.tr = None
            if S.dist > 9.0:
                m = "phase"
                S.leg = None
                S.nt = 0
                S.set = False
        elif m == "trim":
            # bus normal along the direction of flight: take the last error of the angular momentum out
            w = s.o["w"]
            r = s.o["r"]
            rel = st["com"] - CENTER
            R = float(np.linalg.norm(rel))
            ul = rel - (rel @ N_) * N_
            ul = ul / np.linalg.norm(ul)
            el = np.cross(ul, N_)
            el = el if el @ e > 0 else -el
            C = float(R * (st["vel"] @ el) - r * r * w) / r
            S.C = C
            al = float(st["R"].apply([0, 1, 0]) @ el)
            push = 0.0
            # the thrusters push both ways: turn to the nearer side
            if S.tr is None:
                S.tr = dict(t=t, b=None, sg=1.0 if al > 0 else -1.0)
            sg = S.tr["sg"]
            al *= sg
            if S.tr["b"] is None and al > 0.997 and np.linalg.norm(st["w"] - wo) < 0.04:
                S.tr["b"] = t
            if S.tr["b"] is not None:
                push = sg * float(np.clip(-1.2 * C, -0.4, 0.4)) / max(al, 0.9)
            S.sp = S.dist
            S.control(
                cmd,
                st,
                Rot.from_matrix(np.stack([-N_, sg * el, np.cross(-N_, sg * el)], 1)),
                wd=wo,
                wn=min(1.2, s.wn),
                push=push,
                fy=0.6,
            )
            if S.tr["b"] is not None and (abs(C) < 0.0015 or t - S.tr["b"] > 6.0) or t - S.tr["t"] > 15.0:
                m = "hold"
                S.th = t
        s.mode[n] = m
        return m
