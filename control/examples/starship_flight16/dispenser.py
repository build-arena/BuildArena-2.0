"""payload dispenser control: launch locks, lifting arm, door, satellite ejection"""

import math

import numpy as np
from scipy.spatial.transform import Rotation as Rot


# geometry of the rack and of its lifting arm, as built
PITCH = 0.38  # height of one satellite layer
TRAV = 7 * PITCH  # travel of the rack
ARM = 0.90  # length of each of the two links
AXB = 1.08  # east position of the lower pivot
AXT = 0.0  # east position of the pivot at the rack


def arm_ik(h):
    """link angles (from east toward up) that hold the rack at height h above the launch position"""
    dx = AXT - AXB
    dz = h - TRAV / 2
    r = math.hypot(dx, dz)
    c = math.atan2(dz, dx)
    c -= 2 * math.pi * (c > 0)
    q = math.acos(r / 2 / ARM)
    return c - q, c + q


class Dispenser:
    CH = (("sh1", "f1"), ("sh2", "link1"), ("sh3", "rack1"))  # joint, body it turns against

    def __init__(s, rig, ref="f1"):
        s.r = rig
        s.g = rig.g
        s.ref = ref
        s.lay = 0
        s.h = 0.0
        s.v = 0.0
        s.trim = 0.0
        s.tf = 0.0
        s.ef = np.zeros(3)
        s.t = None
        s.off = np.zeros(3)
        s.a0 = arm_ik(0.0)

    def Rb(s, d, t):
        return Rot.from_quat(d[s.g[t]]["rotation"]) * Rot.from_matrix(s.r.P[t]["Rm"]).inv()

    def rel(s, d, t, p):
        return math.degrees((s.Rb(d, p).inv() * s.Rb(d, t)).as_rotvec() @ s.r.P[t]["Rm"][:, 2])

    def measure(s, d):
        Rf = s.Rb(d, s.ref)
        Rk = s.Rb(d, "rack1")
        s.tiltv = np.degrees((Rf.inv() * Rk).magnitude())
        s.q = [s.rel(d, t, p) for t, p in s.CH]
        s.arm = s.q[0]
        s.tilt = math.degrees((Rf.inv() * Rk).as_rotvec()[2])
        p = lambda t: np.array(d[s.g[t]]["position"])
        s.off = Rf.inv().apply(p("rack1") - p(s.ref)) - (s.r.P["rack1"]["origin"] - s.r.P[s.ref]["origin"])
        s.door = -s.rel(d, "doorh", "doorpost")
        s.rv = np.degrees((Rf.inv() * Rk).as_rotvec())

    def turn(s, cmd, t, rate):
        rate = float(np.clip(rate, -120, 120))
        on = abs(rate) > 0.05
        cmd.slider(s.g[t], "rotation-speed", abs(rate) / 100.0 if on else 0.0)
        if on:
            cmd.key(s.g[t], "rightKey" if rate > 0 else "leftKey")

    rv0 = None
    tq = None
    calm = 0.0
    still = 0.0

    def settle(s, t):
        """seconds since the rack last moved: an ejection kicks it, and a satellite released from a swinging rack leaves at an angle"""
        dt = 0.0 if s.tq is None else t - s.tq
        s.tq = t
        x = np.r_[s.rv, 30 * s.off]
        if s.rv0 is None or dt <= 0:
            s.rv0 = x
            return s.still
        w = (x - s.rv0) / dt
        s.rv0 = x
        s.calm = max(float(np.abs(w).max()), s.calm * math.exp(-dt / 0.35))
        s.still = s.still + dt if s.calm < 2.5 and np.abs(s.rv).max() < 4.0 else 0.0
        return s.still

    def unlock(s, cmd):
        for i in (0, 1, 2, 9):
            cmd.key(s.g[f"lockd{i}"], "ExplodeKey")

    def lift(s, cmd, h, t, vmax=0.22, amax=0.12):
        """move the rack straight up to height h: speed and acceleration limited profile, inverse kinematics,
        joint rates fed forward so that the servos only have to correct small errors"""
        dt = 0.0 if s.t is None else min(0.2, t - s.t)
        s.t = t
        e = h - s.h
        want = math.copysign(min(vmax, math.sqrt(2 * amax * abs(e)) * 0.9), e) if abs(e) > 1e-4 else 0.0
        s.v += float(np.clip(want - s.v, -amax * dt, amax * dt))
        s.h += s.v * dt
        # A long control step must not carry the profile past its goal: the arm is almost straight at the ends of its travel
        if abs(h - s.h) < 2e-3 and abs(s.v) < 0.02 or (h - s.h) * e < 0:
            s.h = h
            s.v = 0.0
        J = lambda x: (lambda a: (-(a[0] - s.a0[0]), a[0] - s.a0[0] - a[1] + s.a0[1], a[1] - s.a0[1]))(
            arm_ik(max(-0.1095, min(7 * PITCH + 0.1095, x)))
        )
        w = np.degrees(J(s.h))
        ff = np.degrees(np.array(J(s.h + 0.01)) - np.array(J(s.h - 0.01))) / 0.02 * s.v
        w = w + np.array([0, 0, s.trim])
        # The measured joint angles contain the flex of the arm, and quick feedback on them makes the rack swing ever harder. So the servos follow
        # the profile open loop and correct only the slow part of the error; at rest they are left alone and hold their angle.
        a = min(1.0, dt / 1.2)
        s.tf = s.tf + a * (s.tilt - s.tf)
        s.ef = s.ef + a * (w - np.array(s.q) - s.ef)
        move = abs(s.v) > 1e-3 or s.h != h
        s.trim = float(np.clip(s.trim + 0.08 * s.tf * dt * (abs(s.tf) > 0.4), -15, 15))
        for m, ((t_, _), f) in enumerate(zip(s.CH, ff)):
            s.turn(cmd, t_, f + (0.5 * float(s.ef[m]) if move or abs(s.ef[m]) > 0.8 else 0.0))
        s.err = h - float(s.off[1])
        return s.h == h and abs(s.err) < 0.05

    def door_to(s, cmd, ang, vmax=30.0):
        e = ang - s.door
        s.turn(cmd, "doorh", -float(np.clip(3 * e, -vmax, vmax)) if abs(e) > 0.3 else 0.0)
        return abs(e) < 1

    def eject(s, cmd, n):
        cmd.key(s.g[f"q{n:02d}_dec"], "ExplodeKey")
