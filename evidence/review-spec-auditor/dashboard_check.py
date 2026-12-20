#!/usr/bin/env python3
"""Stage-2 dashboard browser check (Spec-Auditor).

Starts a clean stage-2 image, seeds one exposure, then in headless Chrome:
- before open: no summary-*/exposure-* element visible;
- wrong token: dashboard-error visible, plain wording, no summary shown;
- right token: summary and exposure rows visible;
- every request goes to the service origin only (no other host);
- screenshots at 1280 and 390 px width; checks horizontal overflow at 390 px.
Usage: python dashboard_check.py --repo <stage-2 dir> --out <dir>
"""
import argparse, json, pathlib, sys
sys.path.insert(0, "/workspace/dark-factory-work/harness")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import audit_checks as A
from audit_checks import Client, key, FEED, SCANNER, OPS
from harness import docker_driver as dd
from playwright.sync_api import sync_playwright

results = []
def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + (f" -- {detail}" if detail and not ok else ""))

ap = argparse.ArgumentParser()
ap.add_argument("--repo", required=True)
ap.add_argument("--out", required=True)
a = ap.parse_args()
out = pathlib.Path(a.out); out.mkdir(parents=True, exist_ok=True)

image = dd.build_image(a.repo)
container, base_url, _ = dd.start_service(image, mode=dd.HOST)
try:
    dd.wait_healthy(base_url, timeout=60.0, container=container)
    c = Client(base_url)
    A.reset(c, A.fleet(deployments=2))
    A.release(c, "libz", "1.0.0"); A.release(c, "libz", "1.2.0")
    A.advise(c, "A1", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}], severity=75, day=0)
    A.scan(c, "d1", day=0)
    c.close()
    origin = base_url.rstrip("/")
    hosts = set()
    with sync_playwright() as p:
        br = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        for width, name in ((1280, "desktop"), (390, "narrow")):
            pg = br.new_page(viewport={"width": width, "height": 900})
            pg.on("request", lambda rq: hosts.add(rq.url.split("/")[2]) if rq.url.startswith("http") else None)
            pg.goto(origin + "/dashboard")
            pg.wait_for_load_state("networkidle")
            if name == "desktop":
                hidden = pg.evaluate("""() => [...document.querySelectorAll('[data-testid^=summary-],[data-testid^=exposure-]')]
                    .filter(e => e.offsetParent !== null).length""")
                check("browser.before_open_hidden", hidden == 0, f"{hidden} visible")
                pg.fill("[data-testid=dashboard-token]", "wrong-token")
                pg.click("[data-testid=dashboard-open]")
                pg.wait_for_timeout(500)
                err = pg.locator("[data-testid=dashboard-error]")
                check("browser.wrong_token_error_visible", err.is_visible(), "")
                txt = err.inner_text() if err.is_visible() else ""
                check("browser.wrong_token_error_text", txt.strip() != "", repr(txt))
                pg.fill("[data-testid=dashboard-token]", OPS)
                pg.click("[data-testid=dashboard-open]")
                pg.wait_for_timeout(800)
                check("browser.summary_after_open",
                      pg.locator("[data-testid=summary-day]").is_visible(), "")
                rows = pg.locator("[data-testid='exposure-d1/A1']").count()
                check("browser.exposure_row_present", rows == 1, f"rows={rows}")
                check("browser.error_hidden_after_open", not err.is_visible(), "")
                pg.screenshot(path=str(out / f"{name}.png"), full_page=True)
            else:
                pg.fill("[data-testid=dashboard-token]", OPS)
                pg.click("[data-testid=dashboard-open]")
                pg.wait_for_timeout(800)
                overflow = pg.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
                check("browser.narrow_no_horizontal_overflow", not overflow, "")
                pg.screenshot(path=str(out / f"{name}.png"), full_page=True)
            pg.close()
        br.close()
    external = sorted(h for h in hosts if h not in origin.split("//")[1])
    check("browser.no_external_requests", not external, f"external hosts: {external}")
finally:
    dd.stop(container); dd.remove_image(image)

fails = [r for r in results if not r[1]]
print(f"\n{len(results)-len(fails)}/{len(results)} browser checks passed")
(out / "results.json").write_text(json.dumps(results, indent=1))
sys.exit(1 if fails else 0)
