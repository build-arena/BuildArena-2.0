"""Return of the ship: turn round, deorbit burn, belly first through the air, flip, braking burn past the tower and back, catch by the same two arms that caught the booster."""

import math

import numpy as np

from arc import ac, coast, solve
from nav import elements, snap_plan
from rig import CENTER, Engines, GM, attitude_torque, dens, grav, track_torque, unit


EAST = np.array([1.0, 0, 0])
NORTH = np.array([0, 0, 1.0])
UP = np.array([0, 1.0, 0])
# normal of the orbit: up x flight direction. The body x axis of the ship points along it, so that the heat shield faces the wind and, at the tower, looks away from it
NRM = -NORTH
CR = dict(
    per=250.0,
    db_acc=2.4,
    aoa=70.0,
    wturn=0.2,
    aturn=0.045,
    aflip=0.05,
    ton=2.2,
    aswing=0.13,
    pf=0.35,
    thb=0.0,
    wthb=5.0,
    goal=(10.0, 42.0, -1.5, -16.0),
    thr_max=0.86,
    M0=172.0,
    brake_a=4.6,
    gate_hp=13.0,
    gate_v=4.0,
    td=1.1,
    ctr=1.5,
    lat_T=4.5,
    lat_a=0.16,
    lat_l=0.8,
    lat_m=0.9,
    lat_i=0.1,
    tilt=14.0,
    lat_f=3.0,
    lag=0.25,
    kT=0.945,
    shut_T=6.5,
    wn=1.2,
    hang=8.0,
    slot=0.02,
)
# direction with tilt th from the vertical of the pad, towards the east
ax = lambda th: math.sin(th) * EAST + math.cos(th) * UP
wrap = lambda a: (a + math.pi) % (2 * math.pi) - math.pi


class Ref:
    """tilt set point with limited rate and acceleration"""

    def __init__(s, x):
        s.x = x
        s.v = 0.0
        s.a = 0.0

    def go(s, x, vx, dt, vm, am):
        """follow the moving target x (rate vx)"""
        e = x - s.x
        w = math.copysign(min(vm, math.sqrt(1.7 * am * abs(e)), 1.2 * abs(e)), e) + vx
        a = max(-am, min(am, (w - s.v) / max(dt, 0.02)))
        s.a += (a - s.a) * min(1.0, dt / 0.3)
        s.v += a * dt
        s.x += s.v * dt
        return s.x


def herm(x0, v0, x1, T, t):
    """cubic from x0 with rate v0 to x1 at rest in the time T: value, rate, acceleration"""
    if T <= 1e-3 or t >= T:
        return x1, 0.0, 0.0
    q = t / T
    d = v0 * T
    a = 2 * (x0 - x1) + d
    b = -3 * (x0 - x1) - 2 * d
    return x0 + d * q + b * q * q + a * q**3, (d + 2 * b * q + 3 * a * q * q) / T, (2 * b + 6 * a * q) / T / T


class ShipReturn:
    """phases: turn, wait, deorbit, entry, flip, hold, swing, landing, caught, hung"""

    def __init__(s, F, **kw):
        r = F.r
        s.F = F
        s.c = dict(CR)
        s.c.update(kw)
        s.c["goal"] = (s.c.pop("gx", s.c["goal"][0]), s.c.pop("gh", s.c["goal"][1]), *s.c["goal"][2:])
        s.r = r
        s.ph = "turn"
        s.t0 = None
        s.tl = None
        s.u = None
        s.tup = -9.0
        s.hp = None
        s.off = 9.0
        s.cap = None
        s.ref = None
        t = ["sl0", "sl1", "sl2", "rv0", "rv1", "rv2"] + [f"ax{i}" for i in range(20) if f"ax{i}" in r.g]
        s.en = Engines(r, t)
        s.sea = np.array([q[:2] == "sl" for q in t])
        s.N = len(t)
        s.kT = s.c["kT"]
        s.kn = s.kd = 0.0
        s.pl = 0.0
        s.vl = None
        s.pin0 = (r.P["spin0"]["center"] + r.P["spin1"]["center"]) / 2
        s.A1 = 420.0 * s.N
        s.md = 1.85 * s.N * 0.035
        s.plan0 = s.design()

    # ------------------------------------------------------------ planning in the plane of the orbit: (x east, y up from the middle of the planet, speeds)
    def fly(s, S, M, L, u, rec=None):
        """L: list of (kind, start tilt, start rate, end tilt, duration, thrust from, thrust to) -> end state"""
        x, y, vx, vy = S
        T0 = 0.0
        # on: the engines light so many seconds after the leg began
        for th0, w0, th1, T, p0, p1, on in L:
            n = max(1, int(math.ceil(T / 0.15)))
            dt = T / n
            for i in range(n):
                q = (i + 0.5) * dt
                th = herm(th0, w0, th1, T, q)[0]
                p = 0.0 if q < on else (p0 + (p1 - p0) * min(1.0, q / 0.4)) * s.A1 * s.kT / M
                M -= s.md * (p * M / s.A1 / s.kT) * dt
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
                    rec.append((T0 + q, x, y - 600, vx, vy, th, p * M / s.A1))
            T0 += T
        return x, y, vx, vy

    def legs(s, S, u4, th=None, w=0.0):
        """flip, hold and swing from the belly first attitude"""
        tha, ta, thr, thb = u4
        c = s.c
        th = (math.atan2(S[2], S[3]) - math.radians(c["aoa"])) if th is None else th
        t1 = math.sqrt(6 * abs(tha - th) / c["aflip"])
        tb = math.sqrt(6 * abs(thb - tha) / c["aswing"])
        return [
            (th, w, tha, t1, c["pf"], c["pf"], t1 - c["ton"]),
            (tha, 0.0, tha, max(ta, 0.05), c["pf"], thr, 0.0),
            (tha, 0.0, thb, tb, thr, thr, 0.0),
        ]

    def goal(s, tx=0.0, ty=42.25, pin=8.0):
        g = s.c["goal"]
        return (tx + g[0], 600 + ty + g[1] - pin, g[2], g[3])

    def turned(s, q, d):
        a0 = math.atan2(q[0], q[1])
        b = d / 600.0 - a0
        c, k = math.cos(b), math.sin(b)
        return (q[0] * c + q[1] * k, -q[0] * k + q[1] * c, q[2] * c + q[3] * k, -q[2] * k + q[3] * c)

    def design(s, r=1243.0):
        """nominal return: where along the track the flip has to begin, and at which height"""
        c = s.c
        rp = 600 + c["per"]
        va = math.sqrt(2 * GM * rp / (r * (r + rp)))
        P = [(0.0, r, va, 0.0)]
        best = None
        thb = math.radians(c["thb"])
        while len(P) < 700 and math.hypot(P[-1][0], P[-1][1]) > 690:
            P.append(coast(P[-1], 0.1))
        U = [
            (q, a, b, p)
            for q in (-6.0, -8.0)
            for a, b, p in ((-1.3, 0.03, 0.6), (-1.0, 0.1, 0.6), (-1.6, 0.03, 0.7), (-0.8, 0.3, 0.6))
        ]
        for i in range(len(P) - 1, 0, -2):
            q = P[i]
            h = math.hypot(q[0], q[1]) - 600
            if h > 560:
                break
            for w in U:
                f = lambda u: (lambda Q: s.fly(Q, c["M0"], s.legs(Q, (u[1], u[2] * 10, u[3], thb)), u))(
                    s.turned(q, u[0] * 100)
                )
                u, n = solve(f, w, s.goal(), (-14, -2.8, 0.0, 0.3), (0, 0.3, 1.0, 1.0), (0.01, 0.01, 0.01, 0.01), 30)
                if n < 0.06:
                    # leave some thrust and some holding time to correct errors with
                    L = s.legs(s.turned(q, u[0] * 100), (u[1], u[2] * 10, u[3], thb))
                    fuel = 1.85 * s.N * (c["pf"] * c["ton"] + u[3] * (L[1][3] + L[2][3]))
                    k = fuel + 400 * max(0.0, u[3] - 0.72) + 25 * max(0.0, 1.6 - u[2] * 10) ** 2
                    U = [tuple(u)] + U[-8:]
                    if best is None or k < best[0]:
                        best = (
                            k,
                            h,
                            float(u[0] * 100),
                            float(u[1]),
                            float(u[2] * 10),
                            float(u[3]),
                            fuel,
                            i * 0.1,
                            sum(l[3] for l in L),
                        )
                    break
        return (
            None
            if best is None
            else dict(
                h=best[1],
                d=best[2],
                tha=best[3],
                ta=best[4],
                thr=best[5],
                fuel=round(best[6]),
                t=best[7],
                T=round(best[8], 1),
            )
        )

    def cross(s, S, h):
        """angle (as a distance along the ground) at which the free path sinks through the height h, and the time until then"""
        t = 0.0
        while t < 90.0:
            Q = coast(S, 0.25)
            if math.hypot(Q[0], Q[1]) - 600 < h:
                break
            S = Q
            t += 0.25
        else:
            return None, t
        a, b = math.hypot(S[0], S[1]) - 600, math.hypot(Q[0], Q[1]) - 600
        Q = coast(S, 0.25 * (a - h) / max(a - b, 1e-6))
        return 600 * math.atan2(Q[0], Q[1]), t

    def after_burn(s, S, acc):
        """free path after a deorbit burn that begins now and lowers the orbit to the planned height"""
        x, y, vx, vy = S
        dt = 0.2
        for _ in range(200):
            p = np.array([x, y, 0.0])
            v = np.array([vx, vy, 0.0])
            apo, per = elements(p + CENTER, v)
            if per < s.c["per"]:
                break
            n = math.hypot(vx, vy)
            a, b = ac(x, y, vx, vy)
            vx += dt * (a - acc * vx / n)
            vy += dt * (b - acc * vy / n)
            x += dt * vx
            y += dt * vy
        return s.cross((x, y, vx, vy), s.plan0["h"])[0]

    # ------------------------------------------------------------ flight
    def step(s, t, d, cmd, st, L):
        c = s.c
        dt = 0.04 if s.tl is None else float(np.clip(t - s.tl, 0.001, 0.2))
        s.tl = t
        com, v = st["com"], st["vel"]
        S = (float(com[0]), float(com[1] + 600), float(v[0]), float(v[1]))
        M = st["M"]
        al = math.atan2(S[0], S[1])
        F = s.F
        ev = F.event
        w0 = (S[2] * S[1] - S[3] * S[0]) / (S[0] ** 2 + S[1] ** 2)
        phv = math.atan2(S[2], S[3])
        phi = math.atan2(float(st["axis"] @ EAST), float(st["axis"] @ UP))
        L.update(rph=s.ph)
        if s.ref is None:
            s.ref = Ref(phi)
            s.t0 = t
            ev(t, "ship_turn")
        s.lp = float(s.en.p.sum())
        s.en.off()
        if s.ph in ("turn", "wait", "deorbit", "entry"):
            # the nose goes up and over, never through the wind
            tg = phi_near(
                phv - (math.pi if s.ph != "entry" else math.radians(c["aoa"])),
                s.ref.x if s.ph != "turn" else s.ref.x - 1.0,
            )
            s.ref.go(tg, w0, dt, c["wturn"], c["aturn"])
            want = ax(s.ref.x)
            wo = s.ref.v * NRM
            tau, err = track_torque(st, want, wo, wn=0.8, amax=0.05, roll=NRM)
            tau = tau + st["I"] * st["R"].inv().apply(NRM * s.ref.a)
            L["err"] = round(err, 1)
            fo = np.zeros(3)
            if s.ph == "turn" and abs(s.ref.x - tg) < 0.03 and err < 3:
                s.ph = "wait"
                ev(t, "ship_retrograde")
            if s.ph == "wait":
                if t - s.tup > 0.2:
                    s.tup = t
                    x = s.after_burn(S, c["db_acc"])
                    p = getattr(s, "px", None)
                    s.px = x
                    L["px"] = None if x is None else round(x)
                    if x is not None and p is not None and p < s.plan0["d"] <= x and x - p < 200:
                        s.ph = "deorbit"
                        s.tb = t
                        ev(t, "deorbit_burn", M=round(M, 1), sf=L.get("sf"), h=round(st["h"]))
                        s.cut = 0.0
            if s.ph == "deorbit":
                x, _ = s.cross(S, s.plan0["h"])
                y, _ = s.cross((S[0], S[1], S[2] * (1 - 0.3 / 80), S[3] * (1 - 0.3 / 80)), s.plan0["h"])
                acc = c["db_acc"]
                L["px"] = None if x is None else round(x, 1)
                if x is not None and y is not None:
                    fw = lambda q: (q + 600.0) % (1200 * math.pi) - 600.0
                    k = max(1.0, fw(x - y) / 0.3)
                    rem = fw(x - s.plan0["d"]) / k
                    acc = min(acc, max(0.25, rem / 0.7))
                    L["rem"] = round(rem, 2)
                    if rem < 0.10:
                        s.ph = "entry"
                        ev(t, "deorbit_off", per=round(elements(com, v)[1]), x=round(x, 1), sf=L.get("sf"))
                if s.ph == "deorbit":
                    s.en.allocate(st, M * acc * max(0.0, 1 - err / 20), tau, active=s.sea)
                if t - s.tb > 25:
                    s.ph = "entry"
                    ev(t, "deorbit_off", late=1)
            if s.ph == "entry":
                s.entry(t, S, M, st, L)
            F.sr.emit(cmd, st, fo, tau - s.en.tau)
        elif s.ph in ("flip", "hold", "swing"):
            s.brake(t, dt, d, cmd, st, S, M, L)
        elif s.ph in ("landing", "caught", "hung"):
            s.land(t, dt, d, cmd, st, L)

    def gauge(s, dt, st):
        """how much the engines really give, from the measured acceleration: a few per cent more or less move the end of the braking arc by tens of metres"""
        v = st["vel"]
        g = -grav(st["r"]) * st["up"] - (0.123 * dens(st["h"]) * v if st["h"] < 500 else 0.0)
        s.pl += (s.lp / 2 / s.N - s.pl) * min(1.0, dt / 0.28)
        if s.vl is not None and dt > 0.01:
            am = float(((v - s.vl) / dt - g) @ st["axis"])
            c = s.pl * s.A1 / st["M"]
            w = math.exp(-dt / 2.5)
            if c > 5.0 and abs(am - c) < 0.5 * c and abs(s.lp / 2 / s.N - s.pl) < 0.03:
                s.kn = s.kn * w + am * c * dt
                s.kd = s.kd * w + c * c * dt
            if s.kd > 150.0:
                s.kT = float(np.clip(s.kn / s.kd, 0.88, 1.12))
        s.vl = v.copy()

    def target(s, t, d):
        return np.array(s.F.c["catch_pin"]) + s.F.arms_moved(t, d)

    def entry(s, t, S, M, st, L):
        """choose the moment of the flip: the four numbers of the braking arc (start, tilt, holding time, thrust) follow from height, place and both speeds at its end"""
        if t - s.tup < 0.25:
            return
        s.tup = t
        c = s.c
        P = s.plan0
        s.G = (
            s.goal(s.tg0[0], s.tg0[1], s.pin0[1] - st["cb"][1])
            if hasattr(s, "tg0")
            else s.goal(pin=s.pin0[1] - st["cb"][1])
        )
        x, T = s.cross(S, P["h"])
        s.tgo = T
        if x is None or T > 14.0:
            L.update(tf=round(T, 1), x=None if x is None else round(x))
            return
        thb = math.radians(c["thb"])
        f = lambda u: (lambda Q: s.fly(Q, M, s.legs(Q, (u[1], u[2] * 10, u[3], thb)), u))(coast(S, u[0] * 10))
        u0 = s.u if s.u is not None else (T / 10, P["tha"], P["ta"] / 10, P["thr"])
        u, n = solve(
            f,
            (max(-0.05, u0[0] - 0.025), *u0[1:]),
            s.G,
            (-0.1, -2.8, 0.0, 0.3),
            (1.5, 0.3, 1.0, 1.0),
            (0.01, 0.01, 0.01, 0.01),
            6,
        )
        L.update(
            tf=round(u[0] * 10, 2), sol=[round(math.degrees(u[1])), round(u[2] * 10, 1), round(u[3], 2)], n=round(n, 2)
        )
        if n < 0.5:
            s.u = tuple(u)
        elif s.u is not None:
            s.u = (s.u[0] - 0.025, *s.u[1:])
        q = s.u or (T / 10, P["tha"], P["ta"] / 10, P["thr"])
        if q[0] * 10 < 0.15 or T < -1.0:
            s.ref.x = wrap(s.ref.x)
            s.go(t, "flip", st)
            s.v4 = [q[1], q[2] * 10, q[3], thb, 9.0]
            s.T1 = s.legs(S, s.v4[:4], s.ref.x)[0][3]
            s.F.event(
                t,
                "landing_flip",
                h=round(st["h"]),
                v=round(float(np.linalg.norm(st["vel"]))),
                x=round(S[0]),
                tilt=[round(math.degrees(s.ref.x)), round(math.degrees(q[1]))],
                hold=round(q[2] * 10, 1),
                thr=round(q[3], 2),
                miss=round(n, 2),
            )

    def go(s, t, ph, st=None):
        s.ph = ph
        s.tp = t
        s.a0 = (s.ref.x, s.ref.v)
        s.tq = t

    def rest(s, t):
        """what is left of the braking arc, from the present set point"""
        a, h, p, b, e = s.v4
        x, v = s.ref.x, s.ref.v
        c = s.c
        L = []
        if s.ph == "flip":
            T = max(0.05, s.T1 - (t - s.tp))
            L.append((x, v, a, T, c["pf"], c["pf"], T - c["ton"]))
            x, v = a, 0.0
        if s.ph != "swing":
            L.append(
                (
                    x,
                    v,
                    a,
                    max(0.05, h - (t - s.tp if s.ph == "hold" else 0.0)),
                    c["pf"] if s.ph == "flip" else p,
                    p,
                    0.0,
                )
            )
            L.append((a, 0.0, b, math.sqrt(6 * abs(b - a) / c["aswing"]), p, p, 0.0))
        else:
            L.append((x, v, b, max(0.05, e - t), p, p, 0.0))
        return L

    def brake(s, t, dt, d, cmd, st, S, M, L):
        s.gauge(dt, st)
        c = s.c
        tgt = s.target(t, d)
        s.tg0 = (float(tgt[0]), float(tgt[1]))
        G = s.goal(*s.tg0, s.pin0[1] - st["cb"][1])
        R = s.rest(t)
        left = sum(l[3] for l in R)
        if t - s.tup > 0.2 and left > 1.2:
            s.tup = t
            keep = list(s.v4)
            free = (0, 1, 2, 3) if s.ph != "swing" else (2, 3, 4)
            sc = (1.0, 10.0, 1.0, 1.0, 10.0)
            z = s.v4[4] - t
            lo = (-2.8, 0.05, 0.3, -0.6, t + 0.6 * z)
            hi = (0.3, 9.0, c["thr_max"] + 0.08, 0.5, t + 1.6 * z)

            def f(u):
                for i, x in zip(free, u):
                    s.v4[i] = x * sc[i]
                return s.fly(S, M, s.rest(t), None)

            u, n = solve(
                f,
                [keep[i] / sc[i] for i in free],
                G,
                [lo[i] / sc[i] for i in free],
                [hi[i] / sc[i] for i in free],
                [0.01] * len(free),
                4,
                reg=[(free.index(3), math.radians(c["thb"]), c["wthb"])]
                + ([(2, s.v4[4] / 10, 2.0)] if s.ph == "swing" else []),
            )
            if n < 3.0:
                f(u)
                s.nn = n
            else:
                s.v4 = keep
        a, h, p, b, e = s.v4
        q = t - s.tp
        pw = p
        # set point of the tilt along the arc
        if s.ph == "flip":
            if q >= s.T1:
                s.ref.x, s.ref.v = a, 0.0
                s.go(t, "hold")
                s.F.event(
                    t,
                    "ship_brake",
                    h=round(st["h"]),
                    v=round(float(np.linalg.norm(st["vel"]))),
                    thr=round(p, 2),
                    left=round(left, 1),
                )
            else:
                s.ref.x, s.ref.v, s.ref.a = herm(s.ref.x, s.ref.v, a, s.T1 - q + dt, dt)
                pw = c["pf"] if q >= s.T1 - c["ton"] else 0.0
        if s.ph == "hold":
            s.ref.x += float(np.clip(a - s.ref.x, -0.25 * dt, 0.25 * dt))
            s.ref.v = s.ref.a = 0.0
            if t - s.tp >= h:
                s.go(t, "swing")
                s.v4[4] = t + math.sqrt(6 * abs(b - s.ref.x) / c["aswing"])
        elif s.ph == "swing":
            s.ref.x, s.ref.v, s.ref.a = herm(s.ref.x, s.ref.v, b, e - t + dt, dt)
        # sideways: cancel what is left across the plane of the orbit by the time the arc ends
        T = max(left, 2.0)
        az = float(np.clip(-6 * (st["com"][2] - tgt[2]) / T**2 - 4 * st["vel"][2] / T, -3.0, 3.0))
        acc = pw * s.A1 / M
        want = unit(ax(s.ref.x) + az / max(acc, 5.0) * NORTH)
        tau, err = attitude_torque(st, want, c["wn"], roll=NRM, wroll=0.6, w_ff=NRM * s.ref.v)
        tau = tau + st["I"] * st["R"].inv().apply(NRM * s.ref.a)
        s.en.allocate(st, pw * s.A1, tau, prio=True, wf=0.25 if s.ph == "flip" else 0.8) if pw > 0 else None
        if pw > 0 and not hasattr(s, "lit"):
            s.lit = t
            s.F.event(
                t, "landing_burn_ship", h=round(st["h"]), v=round(float(np.linalg.norm(st["vel"]))), left=round(left, 1)
            )
        s.F.sr.emit(cmd, st, np.zeros(3), tau - s.en.tau)
        L.update(
            kT=round(s.kT, 3),
            err=round(err, 1),
            rest=round(left, 1),
            v4=[round(math.degrees(a)), round(h, 1), round(p, 2), round(math.degrees(b))],
            n=round(getattr(s, "nn", 0.0), 2),
            ref=round(math.degrees(s.ref.x)),
            p=round(float(s.en.p.mean() / 2), 2),
        )
        if s.ph == "swing" and t >= s.v4[4] - 0.25:
            s.ph = "landing"
            s.F.event(
                t,
                "ship_over_pad",
                hp=round(float((st["com"] + st["R"].apply(s.pin0 - st["cb"]) - tgt)[1]), 1),
                x=round(S[0], 1),
                z=round(float(st["com"][2]), 1),
                v=st["vel"].round(1).tolist(),
                tilt=round(st["tilt"], 1),
                sf=L.get("sf"),
            )

    def land(s, t, dt, d, cmd, st, L):
        """the last metres, as for the booster: gate above the open arms, sink between them, wait for them to close, set the pins down, hand the weight over"""
        c = s.c
        F = s.F
        up = st["up"]
        M = st["M"]
        tgt = s.target(t, d)
        pin = st["com"] + st["R"].apply(s.pin0 - st["cb"])
        hp = float(pin[1] - tgt[1])
        vz = -st["vr"]
        g = grav(st["r"])
        off = tgt - pin
        off = off - (off @ up) * up
        n = float(np.linalg.norm(off))
        s.hp = hp
        s.off = n
        s.gauge(dt, st)
        L.update(
            kT=round(s.kT, 3),
            hp=round(hp, 2),
            off=[round(float(off[0]), 2), round(float(off[2]), 2)],
            vz=round(vz, 2),
            tilt=round(st["tilt"], 1),
        )
        closed = F.tw is None or F.tw.closed()
        if s.cap is not None:
            Ts = c["shut_T"]
            q = t - s.cap - 0.2
            x = float(np.clip((q - 0.6) / (Ts - 0.6), 0, 1))
            sh = (1 - x * x * (3 - 2 * x)) * (1 - 0.35 * float(np.clip(q / 1.2, 0, 1)))
            if sh > 0.02 and t - s.cap < Ts + 0.4:
                f = max(0.0, sh * M * g * 0.97 - M * 4 * st["vr"])
                vd = off * 0.5
                vd = vd * min(1, 1.0 / max(np.linalg.norm(vd), 1e-6))
                ah = (vd - st["vh"]) * 1.2 * min(1, 2 * sh)
                ah = ah * min(1, 2.2 / max(np.linalg.norm(ah), 1e-6))
                tau, _ = attitude_torque(st, unit(g * up + ah), 1.2, roll=NRM, wroll=0.5)
                s.en.allocate(st, f, tau * min(1, 2 * sh))
                F.sr.emit(cmd, st, np.zeros(3), (tau - s.en.tau) * min(1, 2 * sh))
                return
            if s.ph != "hung":
                s.ph = "hung"
                s.th = t
                F.event(t, "ship_shutdown", sf=L.get("sf"), tilt=L["tilt"])
            # cold gas calms the swing on the arms
            if t - s.th < c["hang"]:
                tau = -st["I"] * 0.6 * st["wb"]
                F.sr.emit(cmd, st, np.zeros(3), tau)
            return
        if not hasattr(s, "appr"):
            # never sink beside the tower while still over it
            dh = hp - c["gate_hp"]
            ad = c["brake_a"]
            vr = math.sqrt(c["gate_v"] ** 2 + 2 * ad * max(dh, 0))
            av = g + ad * min(1.3, (vz / vr) ** 2) * (dh > 0) + 2.0 * (vz - vr)
            av = max(av, g + 1.5 * (vz - 4.0)) if hp > 26 and off[0] > 1.5 else av
            av = float(np.clip(av, 8.0, g + 9.0))
            if dh < 1.0:
                s.appr = t
                F.event(t, "ship_gate", off=L["off"], hp=round(hp, 1), vz=round(vz, 1), tilt=L["tilt"], sf=L.get("sf"))
        else:
            vd = c["td"] if hp < 4 else min(c["gate_v"], c["td"] + 0.35 * (hp - 4))
            vd = vd * float(np.clip(hp / 1.5, -0.6, 1))
            if not closed:
                vd = min(vd, 1.2 * (hp - 1.3))
            if n > c["ctr"] and hp < 9:
                vd = min(vd, 1.0 * (hp - 6.5))
            s.ez = float(np.clip(getattr(s, "ez", 0.0) + 0.4 * (vz - vd) * dt, -3.0, 3.0))
            av = max(g + 1.5 * (vz - vd) + s.ez, 4.0)
        tau = s.lateral(t, dt, st, tgt, av)
        s.en.allocate(st, M * av / max(float(st["axis"] @ up), 0.7) / s.kT, tau, wf=c["lat_f"])
        F.sr.emit(cmd, st, np.zeros(3), tau - s.en.tau)
        L.update(T=round(s.latT, 1), p=round(float(s.en.p.mean() / 2), 2))
        if hp < 0.75 and n < 0.8 and closed:
            s.tlow = getattr(s, "tlow", t)
        elif hasattr(s, "tlow"):
            del s.tlow
        seated = (hp < 0.35 and abs(vz) < 0.8) or t - getattr(s, "tlow", t) > 1.5
        if seated and closed and n < (0.62 if t - getattr(s, "tlow", t) < 1.0 else 0.85):
            s.cap = t
            s.ph = "caught"
            F.event(t, "ship_catch", off=L["off"], vz=round(vz, 2), tilt=L["tilt"], sf=L.get("sf"))

    def lateral(s, t, dt, st, tgt, av):
        c = s.c
        up = st["up"]
        a_ = st["axis"]
        h = lambda q: q - (q @ up) * up
        p = s.pin0 - st["cb"]
        g_ = max(av, 8.0) / max(float(a_ @ up), 0.7)
        x = h(st["com"] + st["R"].apply([p[0], 0, p[2]]) - tgt)
        v = st["vh"]
        a = g_ * h(a_)
        j = g_ * h(np.cross(st["w"], a_))
        if not hasattr(s, "plans"):
            s.plans = [snap_plan(T) for T in np.arange(c["lat_T"], 22.0, 0.5)]
            s.ei = np.zeros(3)
            s.sn = np.zeros(3)
            s.dtm = dt
        lim = min(c["lat_a"], c["lat_l"] * st["M"] * g_ / st["I"][0])
        near = np.linalg.norm(x) < 1.5 and np.linalg.norm(v) < 1.0
        s.ei = np.clip(s.ei + c["lat_i"] * x * dt * near, -0.6, 0.6)
        s.dtm += 0.1 * (min(dt, 0.2) - s.dtm)
        # The engines follow with a lag q. Shifting every state by q times its own rate turns the chain "command, lag, tilt rate, tilt, speed, place" into one without a lag, so
        # that the plan is right for the slow answer of the engines too (sn: what they give at the moment, seen through the same lag)
        q = c["lag"] + 0.6 * s.dtm
        X = np.stack([x + s.ei + q * v, v + q * a, a + q * j, j + q * s.sn])
        best = None
        for T, Q, Z in s.plans:
            m = max(
                np.linalg.norm(Q @ X, axis=1).max() / g_ / (c["lat_m"] * lim),
                np.linalg.norm(Z @ X, axis=1).max() / g_ / math.tan(math.radians(c["tilt"])),
            )
            if best is None or m < best[0]:
                best = (m, T, Q)
            if m < 1:
                break
        al = np.cross(a_, best[2][0] @ X / g_)
        al = al * min(1, 1.3 * lim / max(np.linalg.norm(al), 1e-6))
        s.latT = best[1]
        s.sn = s.sn + (g_ * np.cross(al, a_) - s.sn) * min(1.0, dt / c["lag"])
        tau, _ = attitude_torque(st, a_, 1.0, roll=NRM, wroll=0.6)
        b = st["R"].inv().apply(al) * st["I"]
        tau[0] = b[0]
        tau[2] = b[2]
        return tau


def phi_near(a, x):
    """the angle a, shifted by whole turns to be the one nearest to x"""
    return a + 2 * math.pi * round((x - a) / (2 * math.pi))
