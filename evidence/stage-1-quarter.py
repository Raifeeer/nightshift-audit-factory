"""Play a full quarter against the service and check no rule breaks + timing."""
import os, subprocess, sys, time, tempfile, signal
sys.path.insert(0, "/workspace/dark-factory-work/harness/challenges/exposure/test")
import world_1 as sim

APP = "/workspace/dark-factory-work/exposure-submission/stage-1/app.py"
PORT = 18120
BASE = f"http://127.0.0.1:{PORT}"

def main():
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 7
    profile = sys.argv[2] if len(sys.argv) > 2 else "medium"
    sizes = {
        "small": dict(deployments=50, teams=5, packages=30, advisories=100, days=30),
        "medium": dict(deployments=150, teams=12, packages=60, advisories=300, days=90),
        "large": dict(deployments=300, teams=20, packages=100, advisories=600, days=180),
    }
    kwargs = sizes[profile]
    tmp = tempfile.mkdtemp()
    env = dict(os.environ, STATE_PATH=tmp + "/s.json", IDEM_PATH=tmp + "/i.jsonl",
               PORT=str(PORT))
    p = subprocess.Popen([sys.executable, "-u", APP], env=env)
    try:
        for _ in range(200):
            try:
                if httpx_get(BASE):
                    break
            except Exception:
                pass
            time.sleep(0.1)
        quarter = sim.make_quarter(seed, **kwargs)
        service = sim.Http(BASE)
        world = sim.World(quarter, service)
        started = time.monotonic()
        world.play()
        sim.audit(world)
        elapsed = time.monotonic() - started
        print(f"profile={profile} seed={seed} days={world.result.days} "
              f"loss={world.result.loss} calls={service.calls} "
              f"slowest={service.slowest:.3f}s elapsed={elapsed:.1f}s")
        service.close()
    finally:
        p.send_signal(signal.SIGKILL)
        p.wait()

def httpx_get(base):
    import httpx
    return httpx.get(base + "/health", timeout=1).status_code == 200

if __name__ == "__main__":
    main()
