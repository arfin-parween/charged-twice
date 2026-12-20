#!/usr/bin/env python3
"""Send requests through a flaky network and count what the server did more than once.

  python retrycheck.py --url "http://127.0.0.1:{port}/checkout" \\
      --json '{"cart": "cart-{i}", "amount": 4999}' --header "Idempotency-Key: {key}" \\
      --serve "python app.py --port {port}" --setup "python seed.py" \\
      --applied "python applied.py" [--check "python check.py"] [-n 200] [--trials 3]

Between the client and your server sits a proxy. It forwards every request, lets the server finish, and
then sometimes loses the response (--drop, default 0.15): the client sees a dropped connection, exactly
like a mobile network or a load balancer timeout. The client retries the same request, with the same
body and headers, the way retry libraries and impatient users do: on connection errors, on timeouts
(--timeout, default 1 s; a slow server gets a retry while the first request is still running), on
--retry-on statuses, and on any response with Retry-After. Operations that still failed are sent once
more at the end on a good network ("the user taps Pay again"); their final answer is what counts.

{i} is the operation number, {key} a unique key per operation (the same on every retry of it),
{trial} the trial number. --applied prints what the server actually did, as JSON: {"op id": count}
or a list of op ids (repeats count). Op ids are --op-id (default "{i}") filled in for each operation.

It reports, per trial: operations applied twice or more, applied while the client was told it failed,
told success but never applied. First a run with no faults, which must be clean.

Exit status: 0 if every operation was applied exactly once when the client was told success (and never
when told failure), 1 if not, 2 on a setup problem.
"""
import argparse
import http.client
import json
import os
import random
import re
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time

TAG = "X-Retrycheck-Attempt"
_IDX = re.compile(r"\{i(?:%(\d+))?\}")


def fill(text, i, key, trial):
    text = _IDX.sub(lambda m: str(i % int(m.group(1))) if m.group(1) else str(i), text)
    return text.replace("{key}", key).replace("{trial}", str(trial))


def sh(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


# ---------------------------------------------------------------- server process

def start_server(cmd, port):
    kw = {"shell": True, "stdout": subprocess.DEVNULL, "stderr": subprocess.PIPE}
    if os.name != "nt":
        kw["start_new_session"] = True
    p = subprocess.Popen(cmd.replace("{port}", str(port)), **kw)
    end = time.time() + 20
    while time.time() < end:
        if p.poll() is not None:
            raise SystemExit("server exited:\n" + p.stderr.read().decode(errors="replace")[-800:])
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            return p
        except OSError:
            time.sleep(0.1)
    stop_server(p)
    raise SystemExit("server did not start listening on port %d" % port)


def stop_server(p):
    if p is None or p.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except OSError:
            pass
    try:
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        p.kill()


# ---------------------------------------------------------------- the flaky proxy

class Faults:
    def __init__(self, drop, seed):
        self.drop, self.seed = drop, seed
        self.dropped = 0
        self.lock = threading.Lock()

    def lose_response(self, tag):
        if not self.drop:
            return False
        r = random.Random("%s|%s" % (self.seed, tag)).random()
        if r < self.drop:
            with self.lock:
                self.dropped += 1
            return True
        return False


class Proxy(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, backend_port, faults):
        self.backend_port = backend_port
        self.faults = faults
        super().__init__(("127.0.0.1", 0), ProxyHandler)


HOP = {"connection", "keep-alive", "proxy-connection", "transfer-encoding", "upgrade", "te", "trailer"}


class ProxyHandler(socketserver.StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline(65537).decode("latin-1").strip()
        if not line:
            return
        method, path, _ = line.split(" ", 2)
        headers = []
        while True:
            h = self.rfile.readline(65537).decode("latin-1")
            if h in ("\r\n", "\n", ""):
                break
            k, v = h.split(":", 1)
            headers.append((k.strip(), v.strip()))
        length = int(next((v for k, v in headers if k.lower() == "content-length"), "0"))
        body = self.rfile.read(length) if length else None
        tag = next((v for k, v in headers if k.lower() == TAG.lower()), None)
        fwd = {k: v for k, v in headers if k.lower() not in HOP and k.lower() != TAG.lower()}
        try:
            c = http.client.HTTPConnection("127.0.0.1", self.server.backend_port, timeout=120)
            c.request(method, path, body=body, headers=fwd)
            r = c.getresponse()
            data = r.read()
            status, reason, rh = r.status, r.reason, r.getheaders()
            c.close()
        except Exception as e:
            msg = ("proxy could not reach the server: %s" % e).encode()
            self.wfile.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s"
                             % (len(msg), msg))
            return
        # the server has done the work; now maybe lose the answer on the way back
        if tag and self.server.faults.lose_response(tag):
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            return
        out = ["HTTP/1.1 %d %s" % (status, reason)]
        for k, v in rh:
            if k.lower() not in HOP and k.lower() != "content-length":
                out.append("%s: %s" % (k, v))
        out.append("Content-Length: %d" % len(data))
        out.append("Connection: close")
        try:
            self.wfile.write(("\r\n".join(out) + "\r\n\r\n").encode("latin-1") + data)
        except OSError:
            pass  # the client already gave up (timeout)


# ---------------------------------------------------------------- the retrying client

class Op:
    __slots__ = ("i", "key", "attempts", "final", "outcomes", "first_final")

    def __init__(self, i, key):
        self.i, self.key = i, key
        self.attempts = 0
        self.final = None
        self.first_final = None
        self.outcomes = []


def run_ops(a, proxy_port, trial, faults_on, timeout=None):
    ops = [Op(i, "k-%d-%d-%s" % (trial, i, a.key_salt)) for i in range(a.n)]
    retry_on = {int(s) for s in a.retry_on.split(",") if s.strip()}
    lock = threading.Lock()
    nxt = [0]

    def do(op):
        method = a.method
        for attempt in range(a.retries + 1):
            op.attempts += 1
            path = fill(a.path, op.i, op.key, trial)
            body = fill(a.json, op.i, op.key, trial).encode() if a.json is not None else None
            hdrs = {k: fill(v, op.i, op.key, trial) for k, v in a.headers.items()}
            if body is not None:
                hdrs.setdefault("Content-Type", "application/json")
            if faults_on:
                hdrs[TAG] = "%d:%d" % (op.i, attempt)
            wait = a.backoff * (2 ** attempt)
            try:
                c = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=timeout or a.timeout)
                c.request(method, path, body=body, headers=hdrs)
                r = c.getresponse()
                r.read()
                c.close()
                op.outcomes.append(str(r.status))
                ra = r.getheader("Retry-After")
                if (r.status in retry_on or ra) and attempt < a.retries:
                    if ra:
                        try:
                            wait = min(float(ra), a.max_wait)
                        except ValueError:
                            pass
                    time.sleep(wait)
                    continue
                op.final = r.status
                return
            except socket.timeout:
                op.outcomes.append("timeout")
            except (http.client.HTTPException, OSError) as e:
                op.outcomes.append("dropped" if isinstance(e, (http.client.RemoteDisconnected,
                                                               ConnectionResetError, ConnectionAbortedError))
                                   else type(e).__name__)
            if attempt < a.retries:
                time.sleep(wait)
        op.final = None  # gave up

    def worker():
        while True:
            with lock:
                if nxt[0] >= len(ops):
                    return
                op = ops[nxt[0]]
                nxt[0] += 1
            do(op)

    ts = [threading.Thread(target=worker) for _ in range(a.concurrency)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    time.sleep(a.settle)  # let requests the client gave up on finish on the server
    if faults_on and a.tap_again:
        # the user sees an error and taps Pay again a little later: same key, good network
        for op in ops:
            op.first_final = op.final
        failed = [op for op in ops if not (op.final and 200 <= op.final < 300)]
        for op in failed:
            path = fill(a.path, op.i, op.key, trial)
            body = fill(a.json, op.i, op.key, trial).encode() if a.json is not None else None
            hdrs = {k: fill(v, op.i, op.key, trial) for k, v in a.headers.items()}
            if body is not None:
                hdrs.setdefault("Content-Type", "application/json")
            try:
                c = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=max(30.0, a.timeout * 10))
                c.request(a.method, path, body=body, headers=hdrs)
                r = c.getresponse()
                r.read()
                c.close()
                op.final = r.status
                op.outcomes.append("tap again: %d" % r.status)
            except (http.client.HTTPException, OSError) as e:
                op.outcomes.append("tap again: " + type(e).__name__)
    return ops


def read_applied(cmd):
    r = sh(cmd)
    if r.returncode != 0:
        raise SystemExit("--applied failed (exit %d):\n%s" % (r.returncode, (r.stderr or r.stdout)[-600:]))
    data = json.loads(r.stdout.strip() or "{}")
    if isinstance(data, list):
        out = {}
        for x in data:
            out[str(x)] = out.get(str(x), 0) + 1
        return out
    return {str(k): int(v) for k, v in data.items()}


def judge(a, ops, applied, trial):
    ok_status = lambda s: s is not None and 200 <= s < 300
    res = {"ops": len(ops), "attempts": sum(o.attempts for o in ops), "told_ok": 0, "told_failed": 0,
           "twice": [], "phantom_fail": [], "lost": [], "once": 0}
    for o in ops:
        oid = fill(a.op_id, o.i, o.key, trial)
        n = applied.get(oid, 0)
        told = ok_status(o.final)
        res["told_ok" if told else "told_failed"] += 1
        if n >= 2:
            res["twice"].append((o, n))
        elif n == 1 and told:
            res["once"] += 1
        if n >= 1 and not told:
            res["phantom_fail"].append(o)
        if n == 0 and told:
            res["lost"].append(o)
    res["bad"] = bool(res["twice"] or res["phantom_fail"] or res["lost"])
    return res


def describe(o, n=None):
    s = "op %d: %s" % (o.i, " -> ".join(o.outcomes))
    if n is not None:
        s += "  (applied %dx)" % n
    return s


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", required=True, help="http://127.0.0.1:{port}/path ({i}, {key} allowed in the path)")
    ap.add_argument("--method", default="POST")
    ap.add_argument("--json", help="request body ({i}, {key}, {trial})")
    ap.add_argument("--header", action="append", default=[], help="'Name: value' ({i}, {key})")
    ap.add_argument("--serve", help="command that starts the server ({port})")
    ap.add_argument("--setup", help="command that resets the data before each run ({trial})")
    ap.add_argument("--applied", required=True, help="command printing what the server applied, per op id")
    ap.add_argument("--op-id", default="{i}", help="how --applied names an operation (default {i})")
    ap.add_argument("--check", help="extra rule to check after each run (exit non-zero = broken)")
    ap.add_argument("-n", type=int, default=200, help="operations per run (default 200)")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--drop", type=float, default=0.15, help="share of responses lost (default 0.15)")
    ap.add_argument("--timeout", type=float, default=1.0, help="client timeout per attempt, s (default 1)")
    ap.add_argument("--retries", type=int, default=3)
    ap.add_argument("--retry-on", default="429,500,502,503,504")
    ap.add_argument("--backoff", type=float, default=0.05)
    ap.add_argument("--max-wait", type=float, default=2.0, help="cap on Retry-After waits, s")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--settle", type=float, default=2.0, help="wait after the last op, s (default 2)")
    ap.add_argument("--key-salt", default="", help="added to every {key}")
    ap.add_argument("--no-tap-again", dest="tap_again", action="store_false",
                    help="don't send failed operations once more at the end (same key, good network)")
    ap.add_argument("--json-out")
    a = ap.parse_args(argv)
    a.headers = {h.split(":", 1)[0].strip(): h.split(":", 1)[1].strip() for h in a.header}

    proc = proxy = None
    try:
        m = re.match(r"https?://[^/]+(/.*)?$", a.url)
        if not m:
            raise SystemExit("bad --url")
        a.path = m.group(1) or "/"
        if a.serve:
            port = free_port()
            proc = start_server(a.serve, port)
        else:
            pm = re.search(r"://[^/:]+:(\d+)", a.url)
            port = int(pm.group(1)) if pm else 80

        faults = Faults(0, 0)
        proxy = Proxy(port, faults)
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        pport = proxy.server_address[1]

        def setup(trial):
            if a.setup:
                r = sh(a.setup.replace("{trial}", str(trial)))
                if r.returncode != 0:
                    raise SystemExit("--setup failed:\n" + (r.stderr or r.stdout)[-600:])

        def check():
            if not a.check:
                return None
            r = sh(a.check)
            return None if r.returncode == 0 else ((r.stdout + r.stderr).strip().splitlines() or ["broken"])[-1]

        print("%s %s  (%d operations, %d at a time)\n" % (a.method, a.path, a.n, a.concurrency))
        results = []
        bad = False

        # 1. no faults and a patient client: what the tests see
        setup(0)
        ops = run_ops(a, pport, 0, False, timeout=max(30.0, a.timeout * 10))
        res = judge(a, ops, read_applied(a.applied), 0)
        rule = check()
        clean = not res["bad"] and rule is None
        bad |= not clean
        print("Reliable network, patient client: %d of %d told success, %d applied twice. %s" % (
            res["told_ok"], res["ops"], len(res["twice"]), "OK" if clean else "BROKEN"))
        if rule:
            print("  rule: " + rule)
        results.append(dict(res, trial=0, twice=len(res["twice"]), phantom_fail=len(res["phantom_fail"]),
                            lost=len(res["lost"]), rule=rule))

        # 2. flaky network
        print("\nFlaky network: %d%% of responses lost after the server did the work, client timeout %.1f s, "
              "up to %d retries%s.\n" % (round(a.drop * 100), a.timeout, a.retries,
                                         "; failed ones tapped again later" if a.tap_again else ""))
        print("  run  attempts  told ok  told failed  applied 2x+  told failed, but applied  told ok, not applied")
        worst = None
        nbad = 0
        rules = []
        for t in range(1, a.trials + 1):
            setup(t)
            proxy.faults = Faults(a.drop, "%s-%d" % (a.key_salt, t))
            ops = run_ops(a, pport, t, True)
            res = judge(a, ops, read_applied(a.applied), t)
            rule = check()
            tb = res["bad"] or rule is not None
            nbad += tb
            if rule:
                rules.append(rule)
            print("  %3d  %8d  %7d  %11d  %11d  %23d  %20d%s" % (
                t, res["attempts"], res["told_ok"], res["told_failed"], len(res["twice"]),
                len(res["phantom_fail"]), len(res["lost"]), "" if tb else "   OK"))
            if worst is None or len(res["twice"]) + len(res["phantom_fail"]) > \
                    len(worst["twice"]) + len(worst["phantom_fail"]):
                worst = res
            results.append(dict(res, trial=t, twice=len(res["twice"]), phantom_fail=len(res["phantom_fail"]),
                                lost=len(res["lost"]), rule=rule))
        bad |= nbad > 0
        print()
        if worst and (worst["twice"] or worst["phantom_fail"] or worst["lost"]):
            for o, n in worst["twice"][:3]:
                print("  " + describe(o, n))
            for o in [p for p in worst["phantom_fail"] if p not in {x for x, _ in worst["twice"][:3]}][:2]:
                print("  " + describe(o) + "  <- the client shows an error, but it was applied")
            for o in worst["lost"][:2]:
                print("  " + describe(o, 0) + "  <- told success, never happened")
        for r in rules[:2]:
            print("  rule: " + r)
        if nbad:
            print("\nBROKEN in %d of %d runs: a retry after a lost response does the work again (or the client "
                  "is told it failed when it didn't)." % (nbad, a.trials))
        else:
            print("OK: every operation was applied exactly once, and the client was told the truth, in every run (%d)."
                  % a.trials)
        if a.json_out:
            with open(a.json_out, "w") as f:
                json.dump([{k: v for k, v in r.items() if k not in ("ops_list",)} for r in results], f,
                          indent=1, default=str)
        return 1 if bad else 0
    except SystemExit as e:
        if isinstance(e.code, str):
            print(e.code)
            return 2
        raise
    finally:
        if proxy:
            proxy.shutdown()
            proxy.server_close()
        stop_server(proc)


if __name__ == "__main__":
    sys.exit(main())
