"""Windows live A/B for #168592. THROWAWAY RUNNER ONLY: it lets the real relaunch helper run.

  python stale_driver.py <gateway tree> <client tree> <label>

<drive>:\\WindowsApps\\<full name> is what Hermes itself accepts as a package folder on a moved-apps
volume, so no MSIX is signed here: package identity, AppX containers and the Store's own delete are NOT
covered. Old and new package folders each hold a copy of this Python and a repo tree. The gateway runs
from the old one; then every file Windows lets us delete there is deleted (python.exe and loaded DLLs
stay, as in the report). Prints one RESULT line per phase.
"""
import http.server, json, os, shutil, stat, subprocess, sys, threading, time
from pathlib import Path

gateway_tree, client_tree, label = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
APPS = Path(os.environ.get("PROOF_DRIVE", "D:") + "\\WindowsApps")
OLD, NEW = (APPS / f"NousResearch.HermesProof_{v}.0.0.0_x64__abcdefghjkmnp" for v in (1, 2))
work = Path(os.environ["RUNNER_TEMP"]) / f"stale-{label}"
home = Path(os.environ["HERMES_HOME"])  # setup-pm's own home: relaunch needs a committed environment
work.mkdir(parents=True, exist_ok=True)
hit, release = threading.Event(), threading.Event()


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        b = b'{"object":"list","data":[{"id":"stub","context_length":200000}]}'
        self.send_response(200); self.send_header("content-length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0))); hit.set(); release.wait(900)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); srv.daemon_threads = True
threading.Thread(target=srv.serve_forever, daemon=True).start()


def say(phase, **kw):
    print("RESULT", json.dumps({"leg": label, "phase": phase, **kw}), flush=True)


def build(pkg, tree, sha):
    shutil.copytree(Path(sys.base_prefix), pkg / "python")
    shutil.copytree(tree, pkg / "repo", ignore=shutil.ignore_patterns(".git", "node_modules"))
    (pkg / "repo" / "install-stamp.json").write_text(json.dumps({
        "schemaVersion": 2, "commit": sha * 40, "commitDate": "2026-12-01T00:00:00+00:00", "branch": "main",
        "builtAt": "2026-12-01T00:00:00+00:00", "dirty": False, "source": "git", "distribution": None,
        "updateMechanism": "self", "baseVersion": "1.1.1", "displayVersion": "1.1.1", "distance": 0,
        "payload": "bootstrap", "tag": None}), encoding="utf-8")


for p in (OLD, NEW):
    shutil.rmtree(p, ignore_errors=True)
build(OLD, gateway_tree, "a"); build(NEW, client_tree, "b")
site = next(p for p in sys.path if p.lower().endswith("site-packages") and "environments" in p.lower())
env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONPATH", "VIRTUAL_ENV", "PSMODULEPATH")}
env.update(HERMES_HOME=str(home), HERMES_KANBAN_HOME=str(home), HERMES_GATEWAY_LOCK_DIR=str(work / "locks"),
           PYTHONUTF8="1")


def cmd(pkg, *a, code=None):
    return [str(pkg / "python" / "python.exe"), *(("-c", code) if code else ("-m", "hermes_cli.main")), *a]


def penv(pkg):
    return {**env, "PYTHONPATH": os.pathsep.join((str(pkg / "repo"), site))}


def client(*a, code=None, timeout=300):
    out = work / "client.out"
    with open(out, "wb") as f:  # a file, never a pipe: a detached child would hold the pipe open
        rc = subprocess.run(cmd(NEW, *a, code=code), env=penv(NEW), cwd=work, stdin=subprocess.DEVNULL, stdout=f,
                            stderr=subprocess.STDOUT, timeout=timeout, check=False).returncode
    return rc, out.read_text(encoding="utf-8", errors="replace").strip()


GUARD = ("from types import SimpleNamespace as N\nimport hermes_cli.main\n"
         "from hermes_cli.gateway_lifecycle_guards import refuse_while_sessions_live\n"
         "refuse_while_sessions_live('restart', N(system=False, interrupt=False))\n")


def ask(phase):
    rc, out = client(code=GUARD)
    _, ens = client("gateway", "ensure", "--json", "--no-replace", "--timeout", "30")
    line = next((x for x in reversed(ens.splitlines()) if x.startswith("{")), "{}")
    v = json.loads(line)
    say(phase, guard_exit=rc, guard=(out.splitlines() or [""])[0], state=v.get("state"), reason=v.get("reason_code"),
        owner_install_gone=v.get("owner_install_gone"), raw=None if v else ens[-300:])


def record():
    try:
        r = json.loads((home / "gateway_state.json").read_text(encoding="utf-8-sig"))
        return r if r.get("gateway_state") == "running" else {}
    except (OSError, ValueError):
        return {}


def gut(pkg):
    left = []
    for d, dirs, files in os.walk(pkg, topdown=False):
        for f in files:
            p = os.path.join(d, f)
            try:
                os.chmod(p, stat.S_IWRITE); os.remove(p)
            except OSError: left.append(p)
        try: os.rmdir(d)
        except OSError: pass
    return left


rc, out = client("pm", "repair")
say("setup", pm_repair_exit=rc, tail=out[-300:])
(home / "config.yaml").write_text(
    f"model:\n  provider: custom\n  default: stub\n  base_url: http://127.0.0.1:{srv.server_port}/v1\n"
    "  api_key: x\n  context_length: 200000\n", encoding="utf-8")
import psutil
gw = turn = None
try:
    gw = subprocess.Popen(cmd(OLD, "gateway", "run", "--force"), env=penv(OLD), cwd=work, stdin=subprocess.DEVNULL,
                          stdout=open(work / "gateway.out", "wb"), stderr=subprocess.STDOUT)
    end = time.time() + 180
    while time.time() < end and not record() and gw.poll() is None: time.sleep(1)
    first = record()
    say("gateway up", pid=first.get("pid"), argv=first.get("argv"), rc=gw.poll())
    turn = subprocess.Popen(cmd(NEW, "chat", "-q", "hello"), env=penv(NEW), cwd=work, stdin=subprocess.DEVNULL,
                            stdout=open(work / "turn.out", "wb"), stderr=subprocess.STDOUT)
    say("turn", reached_provider=hit.wait(180))
    ask("files present")
    left = gut(OLD)
    say("old package deleted", files_left=len(left), sample=[os.path.basename(x) for x in left[:6]],
        gateway_alive=psutil.pid_exists(first["pid"]))
    ask("files deleted")
    release.set()
    t0, new = time.time(), {}
    while time.time() - t0 < 300:
        r = record()
        if r.get("pid") not in (None, first["pid"]) and psutil.pid_exists(r["pid"]): new = r; break
        time.sleep(2)
    say("after the turn failed", seconds=round(time.time() - t0), old_alive=psutil.pid_exists(first["pid"]),
        new_pid=new.get("pid"), runs_from_new_package=str(NEW).lower() in str(new.get("argv")).lower())
    if new: ask("replacement")
finally:
    release.set()
    for pid in {gw and gw.pid, turn and turn.pid, record().get("pid")} - {None}:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
    for log in (home / "logs").glob("*.log"):
        shutil.copy2(log, work / log.name)