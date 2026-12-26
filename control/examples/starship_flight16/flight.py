"""Flight sequence of both stages: ascent, hot staging, booster return and catch, orbit insertion, payload deployment."""

import math
import re

import numpy as np

from deploy import Deploy
from nav import elements, local, snap_plan
from rig import (
    Body,
    CENTER,
    Cmd,
    Engines,
    GM,
    RCS,
    attitude_torque,
    dens,
    engine_force,
    grav,
    slew_torque,
    track_torque,
    unit,
)
from ship_return import ShipReturn
from tower import TowerSeq


EAST = np.array([1.0, 0, 0])
NORTH = np.array([0, 0, 1.0])
CFG = dict(
    t_ign=5.0,
    twr0=1.26,
    ret_late=150.0,
    ret_min=0.0,
    twr=1.53,
    pitch_h0=5.0,
    pitch_h1=230.0,
    pitch_max=50.0,
    pitch_exp=0.8,
    pitch_rate=6.0,
    pitch_acc=2.0,
    stack_wn=0.7,
    meco_fuel=0.40,
    meco_h=284.0,
    orbit_h=600.0,
    vt1=75.0,
    hot_lead=0.5,
    release_after=0.6,
    cos_ballast=0.2,
    b_wn=1.0,
    bb_vr=35.0,
    bb_el=5.0,
    bb_p=1.1,
    flip_w=0.42,
    flip_a=0.22,
    bb_lead=22.0,
    landing_decel=7.6,
    brake_a=7.2,
    clear_t=1.2,
    clear_gap=40.0,
    bk=0.1,
    rvac_gap=5.2,
    land_tilt=14.0,
    trim_end=1.6,
    coast_wn=1.2,
    coast_a=0.05,
    trim_al=20.0,
    ah_brk=2.2,
    th_pos=2.2,
    vh_max=26.0,
    kvh=0.8,
    td_speed=1.1,
    gate=(2.0, 17.0, 0.0),
    gate_v=4.0,
    ctr=1.5,
    lat_T=4.5,
    lat_a=0.3,
    lat_l=0.8,
    lat_m=0.9,
    lat_f=3.0,
    lat_i=0.1,
    coast_k=0.4,
    keep_w=0.15,
    keep_a=0.06,
    trim_a=0.07,
    catch_pin=(0.0, 42.25, 0.0),
    bb_min=0.07,
    bb_len=200.0,
    trim_vr=-999.0,
    circ_a=5.0,
    vrf=12.0,
    seco_h=612.0,
    dep_wait=6.0,
    lean_max=0.55,
    lean_wait=9.0,
    asc_pmax=2.0,
)


class Flight:
    def __init__(s, rig, cfg=None, ship_load=0.0):
        s.c = dict(CFG)
        s.c.update(cfg or {})
        s.r = rig
        P = rig.P
        s.bt = rig.group("booster")
        s.st = [t for t in rig.group("ship")]
        s.stack = Body(rig, s.bt + s.st, "b3")
        s.B = Body(rig, [t for t in s.bt if not t.startswith(("post", "sep"))], "b3")
        s.S = Body(rig, s.st, "s0")
        s.be = Engines(rig, [f"e{i}" for i in range(33)])
        s.sl = ["sl0", "sl1", "sl2"]
        s.rv = ["rv0", "rv1", "rv2"]
        s.se = Engines(rig, s.sl + s.rv)
        s.br = RCS(rig, [t for t in s.bt if t.startswith("br")])
        s.sr = RCS(rig, [t for t in s.st if t.startswith("sr")])
        s.btk = [t for t in s.bt if re.fullmatch(r"b\d+", t)]
        s.bcap = 100.0 * len(s.btk)
        s.stk = [t for t in s.st if re.fullmatch(r"s\d+|lockp\d+", t)]
        s.ph = "hold"
        s.bph = "-"
        s.sph = "-"
        s.t0 = 0
        s.tb = 0
        s.ts = 0
        s.ev = []
        s.log = {}
        s.dt = 0.04
        s.tl = None
        s.inner = np.array([i < 13 for i in range(33)])
        s.core = np.array([i < 3 for i in range(33)])
        s.exit_y = min(P[f"e{i}"]["center"][1] for i in range(33)) - 0.6
        s.pin0 = (P["pin0"]["center"] + P["pin1"]["center"]) / 2
        s.bdir = None
        s.Ti = 0
        s.sepg = None
        s.tw = TowerSeq(rig, -6.1, 66.0, ev=lambda t, n, **k: s.event(t, n, **k)) if "hn0" in P else None
        s.ret = ShipReturn(s) if "spin0" in P and s.tw is not None else None
        # the ship umbilical folds up in the last seconds before ignition
        if s.tw is not None:
            s.tw.tq = max(0.6, s.c["t_ign"] - 4.0)

    def event(s, t, n, **k):
        s.ev.append(dict(t=round(t, 2), ev=n, **k))
        print(f"  ** {t:6.1f} {n}", k, flush=True)

    def masses(s, cmd):
        for t, m in s.r.ballast.items():
            cmd.slider(s.r.g[t], "mass", m)

    def fuel(s, d, tags):
        return sum(float(d[s.r.g[t]]["fuel"][0]) for t in tags if s.r.g[t] in d and d[s.r.g[t]].get("fuel_valid"))

    def bfuel(s, d):
        return s.fuel(d, s.btk)

    def sfuel(s, d):
        return s.fuel(d, s.stk)

    def step(s, t, d):
        s.dt = float(np.clip(t - (s.tl if s.tl is not None else t - 0.04), 0.001, 0.2))
        s.tl = t
        cmd = Cmd()
        s.log = {}
        if s.ph == "scrub":
            return cmd
        if s.ph in ("hold", "ascent"):
            s.ascend(t, d, cmd)
        else:
            s.booster(t, d, cmd)
            s.ship(t, d, cmd)
        if s.tw is not None:
            hp, off, cap = getattr(s, "hp", None), getattr(s, "offn", 9.0), "cap" in s.__dict__
            # the tower is free again: now it looks out for the ship
            if s.sph == "return" and s.tw.ph not in s.tw.SEQ[:-1]:
                hp, off, cap = s.ret.hp, s.ret.off, s.ret.cap is not None
            s.tw.step(cmd, t, d, hp=hp, off=off, caught=cap, down=s.bph == "caught")
            s.log["T"] = dict(
                ph=s.tw.ph,
                x=round(s.tw.H.p.x, 2),
                l={w: round(float(v), 2) for w, v in s.tw.H.l.items()},
                a=[round(sum(q) / 2, 1) for q in s.tw.A.q.values()],
                z=[round(float(x), 2) for x in s.tw.H.h.values()][:4],
                u=round(s.tw.D.u, 1),
            )
        s.be.emit(cmd)
        (s.ret.en if s.sph == "return" else s.se).emit(cmd)
        return cmd

    # ---------------------------------------------------------------- stack
    def arms_moved(s, t, d):
        """how far the roots of the catch arms are from where they were built: the tower creeps on the ground under the blast, and the pins have to land between the stops of the rails"""
        q = [
            np.array(d[s.r.g[h]]["position"]) - np.array(s.r.P[h]["origin"])
            for h in ("hn0", "hs0")
            if h in s.r.g and s.r.g[h] in d
        ]
        if not q:
            return np.zeros(3)
        m = np.mean(q, 0)
        m[1] = 0.0
        n = float(np.linalg.norm(m))
        m = m * min(1.0, 3.0 / max(n, 1e-6))
        o = s.__dict__.setdefault("_am", m)
        s._am = o + (m - o) * min(1.0, s.dt / 1.5)
        return s._am

    def ascend(s, t, d, cmd):
        c = s.c
        st = s.stack.state(d)
        bf = s.bfuel(d)
        up = st["up"]
        h = st["com"][1] - st["cb"][1] if s.ph == "hold" else st["h"] - s.h0
        if s.ph == "hold":
            # the design axis of the pad, not where a leaning stack happens to be
            s.h0 = st["h"]
            s.p0 = st["com"].copy()
            s.p0[0] = s.p0[2] = 0.0
            s.be.off()
            s.lean = float(np.hypot(st["axis"][0], st["axis"][2]) * 57.3)
            s.lok = t if s.lean > c["lean_max"] else getattr(s, "lok", -9.0)
            if t > c["t_ign"] + c["lean_wait"] and s.lok > t - 0.3:
                s.event(t, "scrub", lean=round(s.lean, 2))
                s.ph = "scrub"
                return
            if t >= c["t_ign"] and t - s.lok >= 0.3:
                s.ph = "ascent"
                s.t0 = t
                s.event(t, "ignition", M=round(st["M"], 1), I=st["I"].round().tolist())
            else:
                s.log = dict(ph="hold", M=round(st["M"], 1), bend=round(st["bend"], 2), lean=round(s.lean, 2))
                return
        tt = t - s.t0
        f = float(np.clip((h - c["pitch_h0"]) / (c["pitch_h1"] - c["pitch_h0"]), 0, 1))
        pt = c["pitch_max"] * f ** c["pitch_exp"]
        # pitch command with bounded rate and acceleration: the engines only have a 2 unit lever arm
        s.pitch = getattr(s, "pitch", 0.0)
        q = getattr(s, "pq", 0.0)
        qd = float(np.clip(0.9 * (pt - s.pitch), 0, c["pitch_rate"]))
        a_ = float(np.clip((qd - q) / max(s.dt, 1e-3), -c["pitch_acc"], c["pitch_acc"]))
        s.pq = q + a_ * s.dt
        s.pitch += s.pq * s.dt
        pitch = math.radians(s.pitch)
        pr = math.radians(s.pq)
        pa = math.radians(a_)
        e = unit(EAST - (EAST @ up) * up)
        want = math.cos(pitch) * up + math.sin(pitch) * e
        if h < 60:  # stay over the pad until clear of the tower
            off = st["com"] - s.p0
            off = off - (off @ up) * up
            want = unit(want - 0.012 * off - 0.03 * (st["vel"] - (st["vel"] @ want) * want))
        else:
            vlat = st["vel"] - (st["vel"] @ want) * want
            n = np.cross(up, e)
            want = unit(want - 0.004 * (vlat @ n) * n)
        twr = c["twr0"] + (c["twr"] - c["twr0"]) * min(1, tt / 3.0)
        twr = min(1, tt / 0.6) * twr
        F = st["M"] * grav(st["r"]) * twr
        tau, err = attitude_torque(st, want, c["stack_wn"], roll=NORTH * 0 + EAST, wroll=0.5)
        s.want = want
        ax_ = np.cross(up, e)
        tau, err = attitude_torque(
            st, want, c["stack_wn"], roll=EAST if s.pitch < 20 else None, wroll=0.5, w_ff=ax_ * pr
        )
        tau = tau + st["I"] * st["R"].inv().apply(ax_ * pa)
        s.be.allocate(st, F, tau, active=np.ones(33, bool), pmax=c["asc_pmax"])
        s.sr.emit(cmd, st, np.zeros(3), (tau - s.be.tau))
        s.br.emit(cmd, st, np.zeros(3), np.array([0, tau[1], 0]))
        s.log = dict(
            ph="ascent",
            h=round(h, 1),
            v=round(float(np.linalg.norm(st["vel"])), 1),
            vr=round(st["vr"], 1),
            err=round(err, 1),
            pit=round(s.pitch, 1),
            tilt=round(st["tilt"], 1),
            bf=round(bf),
            sf=round(s.sfuel(d)),
            p=round(float(s.be.p.mean()), 2),
            bend=round(st["bend"], 2),
            M=round(st["M"], 1),
            x=round(st["com"][0], 1),
            z=round(st["com"][2], 1),
        )
        if "liftoff" not in s.__dict__ and h > 1:
            s.liftoff = t
            s.event(t, "liftoff")
        if s.ph == "ascent" and (bf < s.bcap * c["meco_fuel"] or st["h"] > c["meco_h"]):
            s.event(
                t,
                "meco",
                h=round(st["h"]),
                v=st["vel"].round(1).tolist(),
                bf=round(bf),
                downrange=round(st["com"][0], 1),
            )
            s.ph = "stage"
            s.tm = t
            s.bph = "hot"
            s.sph = "hot"
            s.sepdir = st["axis"].copy()
            s.sepref = None

    # ---------------------------------------------------------------- booster
    def land_point(s, p, v, dt=0.12):
        """where the booster comes to rest sideways: free fall down to the start of the landing burn, then a burn that takes the side speed out evenly"""
        p = np.array(p, float)
        v = np.array(v, float)
        t = 0
        a_ld = s.c["landing_decel"]
        while t < 120:
            u, r, h = local(p)
            vz = -float(v @ u)
            if h < 60 or (vz > 0 and h < 420 and vz >= 0.96 * math.sqrt(2 * a_ld * max(h - 33.0, 0))):
                break
            f = lambda p, v: (lambda q: -grav(q[1]) * q[0] - (0.123 * dens(q[2]) * v if q[2] < 500 else 0))(local(p))
            a = f(p, v)
            pm = p + 0.5 * dt * v
            vm = v + 0.5 * dt * a
            p = p + dt * vm
            v = v + dt * f(pm, vm)
            t += dt
        u, r, h = local(p)
        vz = -float(v @ u)
        tb = 2 * max(h - 33 - s.c["gate"][1], 0) / max(vz + s.c["gate_v"], 5.0)
        return p + (v + vz * u) * tb * s.c["bk"], t

    def booster(s, t, d, cmd):
        c = s.c
        st = s.B.state(d)
        tt = t - s.tm
        up = st["up"]
        L = dict(
            ph=s.bph,
            h=round(st["h"], 1),
            vr=round(st["vr"], 1),
            vh=round(float(np.linalg.norm(st["vh"])), 1),
            tilt=round(st["tilt"], 1),
            bf=round(s.bfuel(d)),
            M=round(st["M"], 1),
            n=st["n"],
        )
        s.log["B"] = L
        s.bst = st
        L.update(bend=round(st["bend"], 1), dev=st["dev"], wb=st["wb"].round(2).tolist())
        if s.bph == "hot":
            # inner engines stay lit at a trickle while the ship ignites, then the three latches open
            s.be.allocate(st, 0, np.zeros(3))
            if tt > c["release_after"]:
                for q in [t for t in s.bt if t.startswith("sep")]:
                    cmd.key(s.r.g[q], "ExplodeKey")
                if "sept" not in s.__dict__:
                    s.sept = t
                    s.event(t, "hot_staging")
                if t - s.sept > 0.6:
                    s.bph = "flip"
                    s.tb = t
            tau = -st["I"] * 2 * 0.8 * st["wb"]
            s.br.emit(cmd, st, np.zeros(3), tau)
            return
        pin = st["com"] + st["R"].apply(s.pin0 - st["cb"])
        s.pin = pin
        tgt = np.array(c["catch_pin"]) + s.arms_moved(t, d)
        if s.bph in ("flip", "boost"):
            ip, Tf = s.land_point(st["com"], st["vel"])
            gap = tgt - ip
            gap = gap - (gap @ up) * up
            miss = float(np.linalg.norm(gap))
            if s.bdir is None:
                s.bdir = unit(gap)
            along = float(gap @ s.bdir)
            cross = gap - along * s.bdir
            el = float(np.clip(math.radians(c["bb_el"]) - (st["vr"] - c["bb_vr"]) / 40, 0.0, 1.1))
            want = unit(
                math.cos(el) * unit(s.bdir + np.clip(1 / max(abs(along), 20.0), 0, 1) * cross) + math.sin(el) * up
            )
            tau, err = slew_torque(st, want, c["b_wn"], c["flip_w"], c["flip_a"])
            L.update(err=round(err, 1), along=round(along, 1), Tf=round(Tf, 1))
            if s.bph == "flip":
                # the engines would push the booster back up into the ship: cold gas only until the gap is wide, or the nose points well away from the ship
                q_ = getattr(s, "sst", None)
                dv_ = q_["com"] - st["com"] if q_ else np.array([0, 99.0, 0])
                s.D0 = getattr(s, "D0", None) or float(np.linalg.norm(dv_))
                gap_ = float(np.linalg.norm(dv_)) - s.D0
                an_ = math.degrees(math.acos(float(np.clip(st["axis"] @ unit(dv_), -1, 1))))
                L.update(gap=round(gap_, 1), aship=round(an_))
                if q_:
                    A_ = st["com"] + np.linspace(-16, 20, 13)[:, None] * st["axis"]
                    B_ = q_["com"] + np.linspace(-16, 14, 11)[:, None] * q_["axis"]
                    L["clr"] = round(float(np.linalg.norm(A_[:, None] - B_[None], axis=2).min()), 1)
                if not getattr(s, "clear", False):
                    s.clear = t - s.sept > c["clear_t"] and gap_ > c["clear_gap"]
                if not s.clear:
                    s.be.off()
                else:
                    s.be.allocate(st, 0.0, tau, pmax=1.6, prio=True, wf=0.02)
                if err < 30 and t - s.tb > 1.0:
                    s.bph = "boost"
                    s.tb = t
                    s.event(t, "boostback", along=round(along), h=round(st["h"]))
            else:
                # the thrust in the game follows the slider about .3 s late. With a short taper the engines still pushed after the cut-off, by a different amount every
                # flight, and the landing point moved by up to 15 units, towards the tower. With a long one the cut-off happens at a small, steady thrust
                thr = float(np.clip(along / c["bb_len"], c["bb_min"], 1))
                F = st["M"] * 22 * c["bb_p"] * thr * max(0, math.cos(math.radians(min(err * 1.5, 89))))
                s.be.allocate(st, F, tau, pmax=2.0)
                if along < c["bb_lead"] or t - s.tb > 18:
                    s.bph = "coast"
                    s.tb = t
                    s.event(
                        t,
                        "boostback_off",
                        along=round(along, 1),
                        cross=round(float(np.linalg.norm(cross)), 1),
                        h=round(st["h"]),
                        vr=round(st["vr"], 1),
                        bf=L["bf"],
                    )
            s.br.emit(cmd, st, np.zeros(3), tau - s.be.tau)
            return
        # ---- coast, landing burn, hover into the arms: control the pin point
        hp = pin[1] - tgt[1]
        vz = -st["vr"]
        g = grav(st["r"])
        a_ld = c["landing_decel"]
        vref = (
            math.sqrt(c["td_speed"] ** 2 + 2 * a_ld * max(hp - 3.0, 0))
            if hp > 3
            else c["td_speed"] * np.clip(hp / 3.0, -0.6, 1)
        )
        off = tgt - pin
        off = off - (off @ up) * up
        L.update(
            hp=round(hp, 2),
            vref=round(vref, 1),
            off=[round(off[0], 2), round(off[2], 2)],
            p=round(float(s.be.p.sum()), 1),
        )
        if s.bph == "coast":
            ip, Tf = s.land_point(st["com"], st["vel"])
            gap = tgt - ip
            gap = gap - (gap @ up) * up
            miss = float(np.linalg.norm(gap))
            L.update(miss=round(miss, 1), Tf=round(Tf, 1))
            k = c["coast_k"] * float(np.clip((-st["vr"] - 15) / 25, 0, 1))
            base = unit(up * (1 - k) + k * unit(-st["vel"]))
            dv = gap / max(Tf, 4.0)
            dvn = float(np.linalg.norm(dv))
            s.trim = (
                dvn > (0.25 if getattr(s, "trim", False) else 0.8)
                and hp > 120
                and st["vr"] < c["trim_vr"]
                and st["tilt"] < (60 if getattr(s, "trim", False) else 25)
                and Tf > c["trim_end"]
            )
            want = unit(base + min(0.9, 0.12 * dvn + 0.15) * dv / max(dvn, 1e-6)) if s.trim else base
            tau, err = slew_torque(st, want, c["coast_wn"], 0.35, c["coast_a"], roll=EAST)
            L.update(err=round(err, 1), trim=int(s.trim))
            al = float(np.degrees(np.arccos(np.clip(st["axis"] @ want, -1, 1))))
            if np.linalg.norm(st["wb"][[0, 2]]) > 0.6:
                s.be.allocate(st, 0.0, tau, active=s.inner, pmax=1.0, prio=True, wf=0.05)
            elif s.trim and al < c["trim_al"]:
                s.be.allocate(st, st["M"] * float(np.clip(6 * dvn, 6, 22)), tau, active=s.inner, pmax=1.6)
            else:
                s.be.off()
            _, ta = s.br.emit(cmd, st, np.zeros(3), tau - s.be.tau)
            L.update(tq=(tau / st["I"]).round(2).tolist(), ta=(ta / st["I"]).round(2).tolist())
            if st["vr"] < 0 and vz >= 0.96 * vref and hp < 400:
                s.bph = "landing"
                s.tb = t
                s.event(t, "landing_burn", h=round(st["h"]), vz=round(vz, 1), off=L["off"], bf=L["bf"])
            return
        s.hp = hp if s.bph == "landing" else None
        s.offn = float(np.linalg.norm(off))
        if "cap" in s.__dict__:
            # hand the weight over to the arms smoothly: the tower sways with a period of 3.7 s, and a quick cut-off would load it with nearly twice the weight
            # a third of the weight at once, so that friction holds the pins, the rest slowly
            Ts = c.get("shut_T", 6.5)
            q_ = t - s.cap - 0.2
            x_ = float(np.clip((q_ - 0.6) / (Ts - 0.6), 0, 1))
            sh = (1 - x_ * x_ * (3 - 2 * x_)) * (1 - 0.35 * float(np.clip(q_ / 1.2, 0, 1)))
            s.be.off()
            if sh > 0.02 and s.tw is not None and t - s.cap < Ts + 0.4:
                if "dn5" not in s.__dict__:
                    s.dn5 = 1
                    s.event(t, "step_down", hp=round(hp, 2))
                # keep holding the position over the rails while the engines still carry
                f_ = max(0.0, sh * st["M"] * g * 0.97 - st["M"] * 4 * st["vr"])
                vd = off * 0.5
                vd = vd * min(1, 1.0 / max(np.linalg.norm(vd), 1e-6))
                ah = (vd - st["vh"]) * 1.2 * min(1, 2 * sh)
                ah = ah * min(1, 2.2 / max(np.linalg.norm(ah), 1e-6))
                tau, err = attitude_torque(st, unit(g * up + ah), 1.2, roll=EAST, wroll=0.5)
                s.be.allocate(
                    st,
                    f_,
                    tau * min(1, 2 * sh),
                    active=np.array([i < 3 or (3 <= i < 13 and i % 2 == 1) for i in range(33)]),
                )
                s.br.emit(cmd, st, np.zeros(3), (tau - s.be.tau) * min(1, 2 * sh))
                return
            if s.tw is not None:
                if s.bph != "caught":
                    s.bph = "caught"
                    s.event(t, "booster_shutdown", bf=L["bf"], tilt=L["tilt"])
                return
        gate = np.array(c["gate"])
        # powered approach: steer to the gate above the open arms
        if s.bph == "landing" and "appr" not in s.__dict__:
            # vertical: constant deceleration to the gate speed, tracked with feedback; horizontal: arrive over the gate with no side speed, a little before the height is gone
            dg = tgt + gate - pin
            dh = -dg[1]
            ad = c["brake_a"]
            vr_ = math.sqrt(c["gate_v"] ** 2 + 2 * ad * max(dh, 0))
            tgo = max(2 * max(dh, 0) / (max(vz, 1) + c["gate_v"]), 0.9)
            L["tgo"] = round(tgo, 1)
            av = g + ad * min(1.3, (vz / vr_) ** 2) * (dh > 0) + 2.2 * (vz - vr_)
            av = float(np.clip(av, 6.0, g + 30.0))
            if dh < 2.0:
                s.appr = t
                s.event(
                    t, "gate", off=L["off"], hp=round(hp, 1), vz=round(vz, 1), vh=L["vh"], tilt=L["tilt"], bf=L["bf"]
                )
        else:
            vd_ = c["td_speed"] if hp < 4 else min(c["gate_v"], c["td_speed"] + 0.35 * (hp - 4))
            vd_ = vd_ * np.clip(hp / 1.5, -0.6, 1)
            # do not go below the rails before the arms have closed
            if s.tw is not None and not s.tw.closed():
                vd_ = min(vd_, 1.2 * (hp - 1.3))
            # wait above the arms until centred
            if np.linalg.norm(off) > c["ctr"] and hp < 7:
                vd_ = min(vd_, 1.0 * (hp - 5.0))
            # the sum takes up what the engine model misses
            s.ez = float(np.clip(getattr(s, "ez", 0.0) + 0.4 * (vz - vd_) * s.dt, -3.0, 3.0))
            av = max(g + 1.5 * (vz - vd_) + s.ez, 4.0)
        tau, err = s.lateral(t, st, tgt, av)
        L["T"] = round(err, 1)
        # The thirteen inner engines brake and hover. With the full size engines the booster is a fifth heavier, and eight of them at full thrust exceed its weight by just an
        # eighth: too little to stop a sink rate over the rails. The step down to eight comes when the arms take over the weight
        s.be.allocate(st, st["M"] * av / max(float(st["axis"] @ up), 0.7), tau, active=s.inner, wf=c["lat_f"])
        s.br.emit(cmd, st, np.zeros(3), tau - s.be.tau)
        if hp < 0.75 and np.linalg.norm(off) < 0.8 and (s.tw is None or s.tw.closed()):
            s.tlow = getattr(s, "tlow", t)
        elif "tlow" in s.__dict__:
            del s.tlow
        # the pins rest on the rails: how high that is depends on how far the tower leans
        seated = (hp < 0.35 and abs(vz) < 0.8) or t - getattr(s, "tlow", t) > 1.5
        if (
            seated
            and np.linalg.norm(off) < (0.62 if t - getattr(s, "tlow", t) < 1.0 else 0.85)
            and "cap" not in s.__dict__
            and (s.tw is None or s.tw.closed())
        ):
            s.cap = t
            s.event(t, "catch_position", off=L["off"], vz=round(vz, 2), tilt=L["tilt"], bf=L["bf"])

    def keep(s, t, st):
        """hold the place in the orbit in which the bay door opened: every satellite pushes the ship back a little, and without a correction it would sink by ten units and
        slowly fly through the train it has just built. Body force, from the Clohessy-Wiltshire equations with a weak spring and damper
        """
        o = s.dep.o
        if o is None:
            return np.zeros(3)
        w = o["w"]
        u, e = s.dep.orbit(t)
        n = o["n"]
        p = st["com"] - CENTER
        z = float(p @ n)
        ul = unit(p - z * n)
        el = np.cross(n, ul)
        el = el if el @ e > 0 else -el
        q = float(np.linalg.norm(p - z * n))
        X = np.array([q - o["r"], o["r"] * math.atan2(float(ul @ e), float(ul @ u)), z])
        V = np.array([float(st["vel"] @ ul), o["r"] * (float(st["vel"] @ el) / q - w), float(st["vel"] @ n)])
        k = s.c["keep_w"]
        a = -k * k * X - 2 * k * V - np.array([3 * w * w * X[0] + 2 * w * V[1], -2 * w * V[0], -w * w * z])
        a = a * min(1, s.c["keep_a"] / max(np.linalg.norm(a), 1e-9))
        s.log["kp"] = X.round(1).tolist()
        return st["R"].inv().apply(a[0] * ul + a[1] * el + a[2] * n) * st["M"]

    def lateral(s, t, st, tgt, av):
        """sideways part of the landing. The tilt answers slowly, so a plain position and speed loop overshoots towards the tower and then swings for ten
        seconds. Here every step plans a minimum snap path from the present position, speed, tilt and tilt rate to rest and upright over the arms, takes the
        shortest one that turns the booster no harder than the engines can at the present thrust, and flies its beginning
        """
        c = s.c
        up = st["up"]
        ax = st["axis"]
        h = lambda q: q - (q @ up) * up
        p = s.pin0 - st["cb"]
        g_ = max(av, 8.0) / max(float(ax @ up), 0.7)
        x = h(st["com"] + st["R"].apply([p[0], 0, p[2]]) - tgt)
        v = st["vh"]
        a = g_ * h(ax)
        j = g_ * h(np.cross(st["w"], ax))
        if "plans" not in s.__dict__:
            s.plans = [snap_plan(T) for T in np.arange(c["lat_T"], 20.0, 0.5)]
        lim = min(c["lat_a"], c["lat_l"] * st["M"] * g_ / st["I"][0])
        near = np.linalg.norm(x) < 1.5 and np.linalg.norm(v) < 1.0
        s.ei = np.clip(getattr(s, "ei", np.zeros(3)) + c["lat_i"] * x * s.dt * near, -0.6, 0.6)
        X = np.stack([x + s.ei, v, a, j])
        best = None
        for T, Q, Z in s.plans:
            m = max(
                np.linalg.norm(Q @ X, axis=1).max() / g_ / (c["lat_m"] * lim),
                np.linalg.norm(Z @ X, axis=1).max() / g_ / math.tan(math.radians(c["land_tilt"])),
            )
            if best is None or m < best[0]:
                best = (m, T, Q)
            if m < 1:
                break
        al = np.cross(ax, best[2][0] @ X / g_)
        al = al * min(1, lim / max(np.linalg.norm(al), 1e-6))
        s.latT = best[1]
        tau, _ = attitude_torque(st, ax, 1.0, roll=EAST, wroll=0.6)
        b = st["R"].inv().apply(al) * st["I"]
        tau[0] = b[0]
        tau[2] = b[2]
        return tau, best[1]

    # ---------------------------------------------------------------- ship
    def circ_acc(s, st, vt):
        """acceleration for the insertion burn: four fifths of what six engines really give at this speed, the rest is left for steering"""
        return 0.8 * 0.945 * 6 * engine_force(2.0, vt) / st["M"]

    def ship(s, t, d, cmd):
        c = s.c
        st = s.S.state(d)
        up = st["up"]
        tt = t - s.tm
        apo, per = elements(st["com"], st["vel"])
        s.sst = st
        L = dict(
            ph=s.sph,
            h=round(st["h"], 1),
            vr=round(st["vr"], 1),
            vt=round(float(np.linalg.norm(st["vh"])), 1),
            apo=round(apo),
            per=round(per),
            sf=round(s.sfuel(d)),
            M=round(st["M"], 1),
            n=st["n"],
        )
        s.log["S"] = L
        e = unit(st["vh"]) if np.linalg.norm(st["vh"]) > 5 else unit(EAST - (EAST @ up) * up)
        if s.sph == "hot":
            tau, err = attitude_torque(st, s.sepdir, 0.8)
            # An engine sets fire to everything that burns inside a sphere in front of its nozzle: centre 1.25, radius .45 times its length scale. For the long vacuum
            # engines that is .93 wide and reaches the wooden posts of the hot-staging truss between them; a burning post breaks off about 5 s later, and in the landing
            # burn it fell through the booster. So the three sea-level engines start first and the vacuum engines join once this sphere is clear of the truss
            go = "sept" in s.__dict__
            q_ = getattr(s, "bst", None)
            if go and q_:
                dd = float(np.linalg.norm(st["com"] - q_["com"]))
                if "G0" not in s.__dict__:
                    s.G0 = dd
                L["gap"] = round(dd - s.G0, 2)
                if dd - s.G0 > c["rvac_gap"]:
                    s.rvon = True
            if tt > c["release_after"] - c["hot_lead"]:
                s.se.allocate(
                    st,
                    (1.0 if go else 0.35) * st["M"] * 22,
                    tau if go else np.zeros(3),
                    active=np.array([True] * 3 + [getattr(s, "rvon", False)] * 3),
                )
            else:
                s.se.off()
            s.sr.emit(cmd, st, np.zeros(3), tau - s.se.tau)
            if "sept" in s.__dict__ and t - s.sept > 1.5 and (getattr(s, "rvon", False) or t - s.sept > 4.0):
                s.sph = "burn"
                s.ts = t
                s.sdir = st["axis"].copy()
            return
        # insertion burn with all six engines (at this speed one engine gives only half its thrust), close to level: reach circular speed with no climb rate left
        if s.sph == "circ":
            r = st["r"]
            vt = float(st["vel"] @ e)
            vc = math.sqrt(GM / r)
            g = grav(r) - vt * vt / r
            am = min(c["circ_a"] * min(1, (t - s.ts) / 0.5), s.circ_acc(st, vt))
            dv = vc - vt
            sn = 0.0
            for _ in range(2):
                tgo = max(dv / max(am * math.sqrt(1 - sn * sn), 0.1), 0.4)
                sn = float(np.clip((g / 2 - st["vr"] / tgo) / max(am, 0.1), -0.7, 0.7))
            th = math.asin(sn)
            want = math.cos(th) * e + math.sin(th) * up
            ac = float(np.clip(dv / 0.35, 0, am))
            tau, err = attitude_torque(st, want, 1.0)
            s.se.allocate(st, st["M"] * ac / 0.945, tau)
            s.sr.emit(cmd, st, np.zeros(3), tau - s.se.tau)
            L.update(err=round(err, 1), dv=round(dv, 2))
            if dv < 0.04 or t - s.ts > 25:
                s.sph = "orbit"
                s.ts = t
                s.event(t, "orbit", apo=round(apo), per=round(per), sf=L["sf"], h=round(st["h"]), vr=round(st["vr"], 2))
            return
        if s.sph == "burn":
            ht = c["seco_h"]
            goal = c["vt1"]
            vt = float(st["vel"] @ e)
            g = grav(st["r"]) - vt * vt / st["r"]
            dh = ht - st["h"]
            vrf = c["vrf"]
            Fm = 6 * engine_force(2.0, float(st["vel"] @ st["axis"]))
            amax = max(Fm / st["M"], 2.0)
            T1 = (goal - vt) / (0.8 * amax)
            T2 = dh / (0.55 * (max(st["vr"], 8.0) + vrf))
            tgo = max(T1, T2, 0.4)
            L["tgo"] = round(tgo, 1)
            if tgo > 1.2 or "av0" not in s.__dict__:
                s.av0 = 6 * dh / tgo**2 - (4 * st["vr"] + 2 * vrf) / tgo
            av = float(np.clip(g + s.av0, -0.7 * amax, 0.9 * amax))
            at = max((goal - vt) / max(tgo, 0.6), 0.5)
            av = max(av, -0.12 * at)
            want = unit(av * up + at * e)
            acc = min(amax, math.hypot(av, at))
            Fc = st["M"] * acc * max(0.0, float(st["axis"] @ want))
            wdt = math.radians(30) * s.dt
            ang = math.acos(np.clip(s.sdir @ want, -1, 1))
            s.sdir = want if ang < wdt else unit(s.sdir + (want - s.sdir) * wdt / max(ang, 1e-6))
            tau, err = attitude_torque(st, s.sdir, 1.0)
            act = np.ones(6, bool)
            s.se.allocate(st, Fc, tau, active=act)
            s.sr.emit(cmd, st, np.zeros(3), tau - s.se.tau)
            L.update(err=round(err, 1), amax=round(amax, 1))
            if s.sph == "burn" and vt >= goal - 0.3 or L["sf"] <= 1:
                s.sph = "coast"
                s.ts = t
                s.event(
                    t,
                    "seco",
                    apo=round(apo),
                    per=round(per),
                    sf=L["sf"],
                    h=round(st["h"]),
                    vt=round(vt, 1),
                    vr=round(st["vr"], 1),
                )
            return
        if s.sph == "return":  # the satellites keep their places by themselves, the ship flies home
            s.dep.step(cmd, t, d, st)
            L["D"] = s.dep.log
            s.ret.step(t, d, cmd, st, L)
            return
        s.se.off()
        wo = np.cross(st["com"] - CENTER, st["vel"]) / st["r"] ** 2
        tau, err = track_torque(st, e, wo)
        L["err"] = round(err, 1)
        # the steering thrusters take out what is left of the climb rate, so that the orbit is round
        if s.sph == "orbit":
            v = np.array([-st["vr"], math.sqrt(GM / st["r"]) - float(st["vel"] @ e)])
            a = 1.5 * v * min(1, c["trim_a"] / max(1.5 * np.linalg.norm(v), 1e-9))
            s.sr.emit(cmd, st, st["R"].inv().apply(a[0] * up + a[1] * e) * st["M"], tau)
        else:
            s.sr.emit(cmd, st, s.keep(t, st) if s.sph == "deploy" else np.zeros(3), tau)
        if s.sph == "coast":
            vt = float(st["vel"] @ e)
            g = grav(st["r"]) - vt * vt / st["r"]
            dv = math.sqrt(GM / st["r"]) - vt
            L["tca"] = round(st["vr"] / max(g, 0.05), 1)
            if st["vr"] / max(g, 0.05) < 0.5 * dv / min(c["circ_a"], s.circ_acc(st, vt)) and L["sf"] > 1:
                s.sph = "circ"
                s.ts = t
                s.event(t, "insertion_burn", h=round(st["h"]), vt=round(vt, 1), dv=round(dv, 1))
        elif s.sph in ("orbit", "deploy"):
            if (
                s.sph == "orbit"
                and t - s.ts > c["dep_wait"]
                and err < 1.5
                and np.linalg.norm(st["wb"] - st["R"].inv().apply(wo)) < 0.03
                and (abs(st["vr"]) < 0.05 or t - s.ts > 20.0)
                and "q00_bus" in s.r.g
            ):
                s.sph = "deploy"
                s.ts = t
                s.dep = Deploy(s.r, lambda t, n: s.event(t, n))
                s.S = Body(s.r, [x for x in s.st if not (x[0] == "q" and x[1:3].isdigit())], "s0")
            if s.sph == "deploy":
                s.dep.step(cmd, t, d, st)
                L["D"] = s.dep.log
                # home as soon as the train stands, the bay door is shut and the tower has put the booster aside
                if (
                    s.ret is not None
                    and s.dep.done
                    and t - s.dep.td > 8.0
                    and s.dep.D.door < 4.0
                    and ("fin" in s.dep.__dict__ or t - s.dep.td > c["ret_late"])
                    and s.tw.ph == "ready"
                    and t >= c["ret_min"]
                ):
                    s.sph = "return"
                    s.ts = t
