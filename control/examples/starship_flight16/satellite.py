"""One satellite: state estimate, thruster control and solar wings."""

import math

import numpy as np
from scipy.spatial.transform import Rotation as Rot

from rig import Body, CENTER, RCS


def rotvec_err(R, Rd):
    return (R.inv() * Rd).as_rotvec()


def quat_matrix(q):
    """rotation matrices of an array of quaternions (x,y,z,w)"""
    x, y, z, w = np.moveaxis(q / np.linalg.norm(q, axis=-1, keepdims=True), -1, 0)
    return np.stack(
        [
            1 - 2 * (y * y + z * z),
            2 * (x * y - z * w),
            2 * (x * z + y * w),
            2 * (x * y + z * w),
            1 - 2 * (x * x + z * z),
            2 * (y * z - x * w),
            2 * (x * z - y * w),
            2 * (y * z + x * w),
            1 - 2 * (x * x + y * y),
        ],
        -1,
    ).reshape(q.shape[:-1] + (3, 3))


def states(sats, d):
    """state of many satellites in one go; the result is the same as Sat.state for each. One pass over arrays instead of twenty four over single blocks keeps the control loop fast."""
    out = {}
    sats = [S for S in sats if all(g in d for g in S.G)]
    if not sats:
        return out
    D = [[d[g] for g in S.G] for S in sats]
    A = lambda k: np.array([[q[k] for q in L] for L in D], float)
    p, v, w = A("position"), A("velocity"), A("angular_velocity")
    Rb = quat_matrix(A("rotation")) @ np.stack([S.RT for S in sats])
    off = (Rb @ np.stack([S.O for S in sats])[..., None])[..., 0]
    m = np.stack([S.m for S in sats])
    M = m.sum(1)
    c = p + off
    com = (m[..., None] * c).sum(1) / M[:, None]
    vel = (m[..., None] * v).sum(1) / M[:, None]
    for i, S in enumerate(sats):
        b = S.ib
        R = Rb[i, b]
        rr = (c[i] - com[i]) @ R
        mm = m[i][:, None]
        I = np.diag([(mm * rr**2).sum() + 0.02 * M[i]] * 3) - (mm * rr).T @ rr
        a = []
        for j, (k, ax) in enumerate(S.sb):
            Q = R.T @ Rb[i, k]
            a.append(
                (1, -1)[j]
                * math.degrees(
                    math.atan2(
                        0.5 * float(np.array([Q[2, 1] - Q[1, 2], Q[0, 2] - Q[2, 0], Q[1, 0] - Q[0, 1]]) @ ax),
                        (np.trace(Q) - 1) / 2,
                    )
                )
            )
        u = com[i] - CENTER
        out[S] = dict(
            M=M[i],
            I=I,
            com=com[i],
            vel=vel[i],
            R=Rot.from_matrix(R),
            cb=S.O0 + (com[i] - p[i, b]) @ R,
            w=w[i, b],
            wb=w[i, b] @ R,
            wing=a,
            n=len(S.G),
            up=u / np.linalg.norm(u),
        )
    return out


class Sat:
    """attitude, wing and pointing burns of one satellite"""

    def __init__(s, rig, n):
        s.r = rig
        s.p = f"q{n:02d}_"
        p = s.p
        s.tags = [t for t in rig.P if t.startswith(p)]
        s.b = Body(rig, s.tags, p + "bus")
        s.rcs = RCS(rig, [p + f"t{i}" for i in range(4)], fmax=2.0)
        s.g = rig.g
        s.th = -9.0
        s.nt = 0
        s.set = False
        s.C = 0.0
        s.tr = None
        s.tl = 0.0
        s.tc = 0.0
        s.wing = 0.0
        s.ang = None
        s.free = False
        s.G = [rig.g[t] for t in s.tags]
        s.RT = np.stack([rig.P[t]["Rm"].T for t in s.tags])
        s.O = np.stack([rig.P[t]["center"] - rig.P[t]["origin"] for t in s.tags])
        s.m = np.array([rig.mass(t) for t in s.tags])
        s.ib = s.tags.index(p + "bus")
        s.O0 = rig.P[p + "bus"]["origin"]
        s.sb = [(s.tags.index(p + f"sb{i}"), rig.P[p + f"sb{i}"]["Rm"][:, 2]) for i in (0, 1)]

    def state(s, d):
        r = s.r
        bus = d[r.g[s.p + "bus"]]
        R = Rot.from_quat(bus["rotation"]) * Rot.from_matrix(r.P[s.p + "bus"]["Rm"]).inv()
        m = []
        c = []
        v = []
        for t in s.tags:
            q = d.get(r.g[t])
            if q is None:
                continue
            # the game reports the speed of the centre of mass
            P = r.P[t]
            Rb = Rot.from_quat(q["rotation"]) * Rot.from_matrix(P["Rm"]).inv()
            off = Rb.apply(P["center"] - P["origin"])
            m.append(r.mass(t, d))
            c.append(np.array(q["position"]) + off)
            v.append(np.array(q["velocity"]))
        m = np.array(m)
        c = np.array(c)
        v = np.array(v)
        M = m.sum()
        com = (m[:, None] * c).sum(0) / M
        vel = (m[:, None] * v).sum(0) / M
        cb = r.P[s.p + "bus"]["origin"] + R.inv().apply(com - np.array(bus["position"]))
        rr = R.inv().apply(c - com)
        x2 = (m[:, None] * rr**2).sum(0)
        I = np.diag([x2.sum() + 0.02 * M] * 3) - (m[:, None, None] * rr[:, :, None] * rr[:, None, :]).sum(0)
        a = []
        for i in (0, 1):
            q = d.get(r.g[s.p + f"sb{i}"])
            a.append(
                None
                if q is None
                else (1, -1)[i]
                * math.degrees(
                    (
                        R.inv() * Rot.from_quat(q["rotation"]) * Rot.from_matrix(r.P[s.p + f"sb{i}"]["Rm"]).inv()
                    ).as_rotvec()
                    @ r.P[s.p + f"sb{i}"]["Rm"][:, 2]
                )
            )
        w = np.array(bus["angular_velocity"])
        return dict(
            M=M,
            I=I,
            com=com,
            vel=vel,
            R=R,
            cb=cb,
            w=w,
            wb=R.inv().apply(w),
            wing=a,
            n=len(m),
            up=(com - CENTER) / np.linalg.norm(com - CENTER),
        )

    def control(s, cmd, st, Rd, wd=None, push=0.0, wn=1.0, wmax=0.35, amax=0.8, fy=None):
        """slew to Rd (rotation of the as-built frame) at a bounded rate; push: acceleration along the bus normal; fy: how strictly that force is kept while the thrusters also turn the satellite"""
        e = rotvec_err(st["R"], Rd)
        n = float(np.linalg.norm(e))
        w = st["wb"]
        wr = st["R"].inv().apply(wd) if wd is not None else np.zeros(3)
        wc = wr + e / max(n, 1e-9) * min(0.5 * wn * n, wmax, math.sqrt(amax * n))
        a = 2 * wn * (wc - w)
        a = a * min(1, amax / max(np.linalg.norm(a), 1e-9))
        tau = st["I"] @ a + np.cross(w, st["I"] @ w)
        F = np.array([0, push * st["M"], 0])
        s.rcs.emit(cmd, st, F, tau, wF=(0.02, fy, 0.02) if fy else 0.02 if not push else 0.08, dead=0.004)
        s.err = math.degrees(n)
        return s.err

    def wing_to(s, cmd, st, target, rate=40.0):
        """swing both wings to `target` degrees out of the stowed position"""
        for i, w in enumerate(st["wing"]):
            if w is None:
                continue
            e = target - w
            g = s.r.g[s.p + f"sb{i}"]
            sp = min(rate / 100.0, abs(e) * 0.04) if abs(e) > 0.5 else 0.0
            cmd.slider(g, "rotation-speed", sp)
            if sp:
                cmd.key(g, "rightKey" if (e > 0) == (i == 0) else "leftKey")
