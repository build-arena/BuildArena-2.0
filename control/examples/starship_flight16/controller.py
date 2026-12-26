"""Starship Flight 16 replica: unattended flight software for Super Heavy B23, Starship S43, 24 Starlink satellites and the launch tower.

Run through ``run.py`` (rebuild + launch) on LONE ORB. The controller binds the hardware named in parts.py (build IDs) to this run's
GUIDs via rebuild_manifest.json. One loop flies both stages, the satellites and the tower at the same time.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from controller_sdk import ControllerClient, targets_by_guid  # noqa: E402
from controller_sdk.protocol import ENV_RUN_DIR  # noqa: E402

from flight import Flight  # noqa: E402
from rig import Rig  # noqa: E402
from shots import SHOTS  # noqa: E402

MAX_DURATION = 480.0  # seconds of simulation
END_HOLD = 12.0  # seconds after the last goal
GOALS = {"booster_parked", "constellation_ready", "ship_shutdown"}


class Cameras:
    """switches the machine's own cameras by the events of the flight"""

    def __init__(self, client):
        self.client = client
        self.next = 0
        self.current = None

    def update(self, t, events):
        seen = {"start": 0.0}
        for e in events:
            seen.setdefault(e["ev"], e["t"])
        due = [i for i in range(self.next, len(SHOTS)) if SHOTS[i][1] in seen and t >= seen[SHOTS[i][1]] + SHOTS[i][2]]
        if not due:
            return
        self.next = due[-1] + 1
        name = SHOTS[due[-1]][0]
        if name != self.current:
            self.current = name
            try:
                self.client.switch_camera(name)
            except (KeyError, ValueError, RuntimeError) as error:
                print(f"  camera {name}: {error}", flush=True)


def failed_start(t, flight):
    """reason why this start cannot fly, or None

    In a used scene the game can start a simulation in which it stops updating blocks (a NullReferenceException in every physics step):
    the hoist ropes never hold and the engines never burn.
    """
    log = flight.log
    if flight.ph == "scrub":
        return "the stack leans on its pad"
    heights = (log.get("T") or {}).get("z")
    if flight.ph == "hold" and t > 0.3 and heights and sum(heights) / len(heights) < -2.0:
        return "the hoist ropes do not hold"
    if flight.ph == "ascent" and t > flight.t0 + 4.0 and log.get("h", 99.0) < 0.5:
        return "the engines do not burn"
    return None


def main() -> int:
    run_dir = Path(os.environ[ENV_RUN_DIR])
    guids = json.loads((run_dir / "rebuild_manifest.json").read_text(encoding="utf-8"))["build_id_to_guid"]
    flight = Flight(Rig(guids))
    client = ControllerClient.from_environment(poll_interval=0.003)
    client.arm()
    steps = (run_dir / "steps.jsonl").open("w", encoding="utf-8")
    status = 1
    try:
        frame = client.wait_until_running(timeout=120)
        client.load_block_table()
        cameras = Cameras(client)
        t0, w0, last, done = frame.simulation_time, time.time(), -10.0, None
        while True:
            t = frame.simulation_time - t0
            command = flight.step(t, targets_by_guid(frame, block_guids=client._block_guids))
            keys, sliders = command.out()
            client.send_sliders(sliders)
            client.send_channels(channels=keys)
            cameras.update(t, flight.ev)
            alive = frame.machine.alive_block_count
            record = {"t": round(t, 3), "wall": round(time.time() - w0, 2), "alive": alive, **flight.log}
            steps.write(json.dumps(record, default=float) + "\n")
            if t - last >= 5.0:
                last = t
                print(f"  t={t:6.1f} alive={alive} {json.dumps(flight.log, default=float)[:300]}", flush=True)
            reason = failed_start(t, flight)
            if reason:
                print(f"Launch scrubbed: {reason}.", flush=True)
                # run_example.py starts the simulation again when it finds this file
                (run_dir / "failed_start.json").write_text(json.dumps({"time": t, "reason": reason}), encoding="utf-8")
                break
            if done is None and GOALS <= {e["ev"] for e in flight.ev}:
                done = t
                status = 0
            if t > MAX_DURATION or (done is not None and t > done + END_HOLD):
                break
            frame = client.next_sample(timeout=20)
    finally:
        steps.close()
        (run_dir / "flight_events.json").write_text(json.dumps(flight.ev, indent=1, default=float), encoding="utf-8")
        client.close()
    return status


if __name__ == "__main__":
    raise SystemExit(main())
