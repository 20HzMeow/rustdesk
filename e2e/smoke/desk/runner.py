#!/usr/bin/env python3
# Desktop smoke test: install the package, register the device at the test server, change the
# device ID from the command line, and open a session to the test peer.
#   runner.py <secret file> <build|nightly> <package dir> <public dir> <sealed dir>
# The job log and the public directory get step results only. Whatever the app printed, its logs
# and the screenshots go to the sealed directory, which leaves the job encrypted.
import datetime, glob, hashlib, os, re, secrets, shutil, signal, socket, struct, subprocess, sys, time, traceback

WIN = os.name == 'nt'
ALIAS = 'smoke-host.test'
# Never talk to the public servers from a test machine, whatever the settings end up being.
OFFLINE_HOSTS = ['rs-ny.rustdesk.com', 'rs-sg.rustdesk.com', 'rs-cn.rustdesk.com', 'admin.rustdesk.com']

if WIN:
    WINDIR = os.environ.get('SystemRoot', r'C:\Windows')
    EXE = os.path.join(os.environ.get('ProgramFiles', r'C:\Program Files'), 'RustDesk', 'RustDesk.exe')
    CORE = os.path.join(os.path.dirname(EXE), 'librustdesk.dll')
    USER_HOME = os.path.join(os.environ.get('APPDATA', ''), 'RustDesk')
    USER_CFG, USER_LOG = os.path.join(USER_HOME, 'config'), os.path.join(USER_HOME, 'log')
    SVC_HOME = os.path.join(WINDIR, 'ServiceProfiles', 'LocalService', 'AppData', 'Roaming', 'RustDesk')
    SVC_CFG, SVC_LOG = os.path.join(SVC_HOME, 'config'), os.path.join(SVC_HOME, 'log')
    HOSTS = os.path.join(WINDIR, 'System32', 'drivers', 'etc', 'hosts')
    ROOT = []
else:
    APP = '/Applications/RustDesk.app'
    EXE = APP + '/Contents/MacOS/RustDesk'
    CORE = APP + '/Contents/Frameworks/liblibrustdesk.dylib'
    USER_CFG = os.path.expanduser('~/Library/Preferences/com.carriez.RustDesk')
    USER_LOG = os.path.expanduser('~/Library/Logs/RustDesk')
    SVC_CFG = '/var/root/Library/Preferences/com.carriez.RustDesk'
    SVC_LOG = '/var/root/Library/Logs/RustDesk'
    HOSTS = '/etc/hosts'
    # -H: a root command keeps its own settings copy in root's home, not in the user's
    ROOT = ['sudo', '-H']
    UID = os.getuid()
    AGENT, DAEMON = 'com.carriez.RustDesk_server', 'com.carriez.RustDesk_service'


class S:
    pass


PUBDIR = SEALED = ''
PUB = DET = None
FAILED = []


def utc():
    return datetime.datetime.now(datetime.timezone.utc)


def det(msg):
    DET.write('[%s] %s\n' % (utc().strftime('%H:%M:%S.%f')[:-3], msg))
    DET.flush()


def pub(msg):
    for v in getattr(S, 'hide', []):
        msg = msg.replace(v, '***')
    line = '[%s] %s' % (utc().strftime('%H:%M:%S'), msg)
    print(line, flush=True)
    PUB.write(line + '\n')
    PUB.flush()
    det('PUBLIC ' + msg)


def check(name, ok, text):
    if not ok:
        FAILED.append(name)
    pub('%s: %s - %s' % (name, 'PASS' if ok else 'FAIL', text))


def hide(value):
    if value and value not in S.hide:
        S.hide.append(value)
        print('::add-mask::' + value, flush=True)


def run(cmd, timeout=60, root=False):
    full = (ROOT if root else []) + cmd
    t = time.time()
    try:
        p = subprocess.run(full, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        rc, out, err = p.returncode, p.stdout.decode('utf-8', 'replace'), p.stderr.decode('utf-8', 'replace')
    except subprocess.TimeoutExpired as e:
        rc, out, err = -1, (e.stdout or b'').decode('utf-8', 'replace'), 'no exit within %s s' % timeout
    except OSError as e:
        rc, out, err = -2, '', 'os error %s' % e
    det('$ %s\n    rc %s, %.1f s\n    out: %r\n    err: %r' % (' '.join(full), rc, time.time() - t, out.strip(), err.strip()[-600:]))
    return rc, out, err


def last_line(text):
    lines = [l.strip() for l in text.replace('\r', '').split('\n') if l.strip()]
    return lines[-1] if lines else ''


def app(args, root=False, timeout=60):
    return run([EXE] + args, timeout=timeout, root=root)


def get_id():
    v = last_line(app(['--get-id'], timeout=30)[1])
    return v if re.fullmatch(r'[A-Za-z0-9_-]{6,16}', v) else ''


def opt_get(k):
    return last_line(app(['--option', k], root=True, timeout=30)[1])


def opt_set(k, v):
    app(['--option', k, v], root=True, timeout=30)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def new_id():
    return 's' + ''.join(secrets.choice('abcdefghijkmnpqrstuvwxyz23456789') for _ in range(9))


# ---- what the server says about an ID (the same query the app's own peer list makes)

def varint(n):
    out = b''
    while True:
        b = n & 0x7f
        n >>= 7
        if n:
            out += bytes([b | 0x80])
        else:
            return out + bytes([b])


def field(num, data):
    if isinstance(data, str):
        data = data.encode()
    return varint(num << 3 | 2) + varint(len(data)) + data


def frame(data):
    n = len(data)
    if n <= 0x3f:
        return bytes([n << 2]) + data
    if n <= 0x3fff:
        return struct.pack('<H', n << 2 | 1) + data
    v = n << 2 | 2
    return struct.pack('<H', v & 0xffff) + bytes([v >> 16]) + data


def read_exact(s, n):
    b = b''
    while len(b) < n:
        c = s.recv(n - len(b))
        if not c:
            raise EOFError
        b += c
    return b


def read_varint(data, i):
    n = shift = 0
    while True:
        b = data[i]
        i += 1
        n |= (b & 0x7f) << shift
        shift += 7
        if not b & 0x80:
            return n, i


def parse(data):
    i, out = 0, {}
    while i < len(data):
        k, i = read_varint(data, i)
        if k & 7 == 0:
            v, i = read_varint(data, i)
        elif k & 7 == 2:
            ln, i = read_varint(data, i)
            v, i = data[i:i + ln], i + ln
        else:
            raise ValueError('wire type')
        out.setdefault(k >> 3, []).append(v)
    return out


def online(ids, host=None, port=None):
    s = socket.create_connection((host or ALIAS, port or S.port - 1), timeout=5)
    try:
        s.sendall(frame(field(23, field(1, 'watcher') + b''.join(field(2, x) for x in ids))))
        first = read_exact(s, 1)[0]
        head = bytes([first]) + read_exact(s, first & 3)
        resp = parse(read_exact(s, int.from_bytes(head, 'little') >> 2))
    finally:
        s.close()
    states = parse(resp[24][0]).get(1, [b''])[0] if 24 in resp else b''
    return [i // 8 < len(states) and bool(states[i // 8] >> (7 - i % 8) & 1) for i in range(len(ids))]


def is_online(an_id):
    for _ in range(3):
        try:
            return online([an_id])[0]
        except Exception as e:
            det('online query: %s' % type(e).__name__)
            time.sleep(1)
    return None


def wait_state(an_id, want, secs):
    t = time.time()
    while time.time() - t < secs:
        if is_online(an_id) == want:
            return time.time() - t
        time.sleep(1)
    return None


def wait_registered(secs):
    """The device's current ID and how long it took until the server called it online."""
    t, cur = time.time(), ''
    while time.time() - t < secs:
        cur = get_id()
        if cur:
            hide(cur)
            if is_online(cur):
                return cur, time.time() - t
        time.sleep(1)
    return cur, None


# ---- logs and screenshots

STAMP = re.compile(r'^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+) ([+-]\d\d):?(\d\d)\]')


def log_lines(dirs, since):
    out = []
    for d in dirs:
        for f in glob.glob(os.path.join(d, '**', '*.log'), recursive=True):
            try:
                if os.path.getmtime(f) < since - 2:
                    continue
                cur = 0.0
                with open(f, encoding='utf-8', errors='replace') as fh:
                    for line in fh:
                        m = STAMP.match(line)
                        if m:
                            try:
                                cur = datetime.datetime.strptime(
                                    '%s %s%s' % (m.group(1)[:26], m.group(2), m.group(3)), '%Y-%m-%d %H:%M:%S.%f %z').timestamp()
                            except ValueError:
                                pass
                        if cur >= since:
                            out.append((cur, os.path.relpath(f, d), line.rstrip()))
            except OSError:
                pass
    return sorted(out)


def shot(name):
    path = os.path.join(SEALED, 'shots', name + '.png')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if WIN:
        ps = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
              "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
              "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
              "$g=[System.Drawing.Graphics]::FromImage($bmp);"
              "$g.CopyFromScreen($b.Left,$b.Top,0,0,$bmp.Size);"
              "$bmp.Save('%s')" % os.path.abspath(path).replace("'", "''"))
        run(['powershell', '-NoProfile', '-Command', ps], timeout=60)
    else:
        run(['screencapture', '-x', path], timeout=60)
    return os.path.exists(path)


def copy_logs():
    dst = os.path.join(SEALED, 'logs')
    os.makedirs(dst, exist_ok=True)
    try:
        shutil.copytree(USER_LOG, os.path.join(dst, 'user'), dirs_exist_ok=True)
    except Exception as e:
        det('user logs: %s' % e)
    if WIN:
        try:
            shutil.copytree(SVC_LOG, os.path.join(dst, 'service'), dirs_exist_ok=True)
        except Exception as e:
            det('service logs: %s' % e)
    else:
        run(['sudo', 'cp', '-R', SVC_LOG, os.path.join(dst, 'service')])
        for f in ('/var/log/rustdesk_service.out', '/var/log/rustdesk_service.err'):
            run(['sudo', 'cp', f, dst])
        run(['sudo', 'chown', '-R', str(UID), dst])


# ---- machine setup

def hosts():
    text = '\n%s %s\n' % (S.ip, ALIAS) + ''.join('127.0.0.1 %s\n' % h for h in OFFLINE_HOSTS)
    if WIN:
        with open(HOSTS, 'a', newline='\r\n') as f:
            f.write(text)
        run(['ipconfig', '/flushdns'])
    else:
        subprocess.run(['sudo', 'tee', '-a', HOSTS], input=text.encode(), stdout=subprocess.DEVNULL, check=True)
        run(['sudo', 'dscacheutil', '-flushcache'])
        run(['sudo', 'killall', '-HUP', 'mDNSResponder'])
    for _ in range(10):
        try:
            if socket.gethostbyname(ALIAS) == S.ip:
                return True
        except OSError:
            pass
        time.sleep(1)
    return False


def settings():
    return ("rendezvous_server = ''\nnat_type = 0\nserial = 0\n\n[options]\n"
            "custom-rendezvous-server = '%s:%d'\napi-server = 'http://%s:%d'\nkey = '%s'\ndisable-udp = 'Y'\n"
            % (ALIAS, S.port, ALIAS, S.port - 2, S.key))


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n') as f:
        f.write(text)
    if not WIN:
        os.chmod(path, 0o600)


def write_settings():
    put(os.path.join(USER_CFG, 'RustDesk2.toml'), settings())
    put(os.path.join(USER_CFG, 'RustDesk_local.toml'), "[options]\naccess_token = '%s'\n" % S.token)
    if WIN:
        try:
            put(os.path.join(SVC_CFG, 'RustDesk2.toml'), settings())
        except OSError as e:
            det('service settings not written before the install: %s' % e)
    else:
        run(['sudo', 'mkdir', '-p', SVC_CFG])
        run(['sudo', 'cp', os.path.join(USER_CFG, 'RustDesk2.toml'), SVC_CFG + '/RustDesk2.toml'])


def svc_state():
    m = re.search(r'STATE\s*:\s*\d+\s+(\w+)', run(['sc', 'query', 'RustDesk'], timeout=30)[1])
    return m.group(1) if m else ''


def install(variant, pkg):
    if WIN:
        found = glob.glob(os.path.join(pkg, '**', 'rustdesk.exe' if variant == 'build' else 'rustdesk-*.exe'), recursive=True)
        if not found:
            return False
        src = os.path.abspath(found[0])
        det('package %s sha256 %s' % (src, sha256(src)))
        with open(os.path.join(SEALED, 'install.out'), 'wb') as o:
            subprocess.Popen([src, '--silent-install'], stdin=subprocess.DEVNULL, stdout=o, stderr=subprocess.STDOUT)
        t = time.time()
        while time.time() - t < 420:
            if os.path.exists(EXE) and svc_state() == 'RUNNING':
                return True
            time.sleep(3)
        return False
    if variant == 'build':
        found = glob.glob(os.path.join(pkg, '**', '*.zip'), recursive=True)
        if not found:
            return False
        det('package %s sha256 %s' % (found[0], sha256(found[0])))
        run(['ditto', '-x', '-k', found[0], 'unpacked'], timeout=300)
        src = 'unpacked/RustDesk.app'
    else:
        found = glob.glob(os.path.join(pkg, '*.dmg'))
        if not found:
            return False
        det('package %s sha256 %s' % (found[0], sha256(found[0])))
        run(['hdiutil', 'attach', '-nobrowse', '-readonly', '-mountpoint', 'mnt', found[0]], timeout=300)
        src = 'mnt/RustDesk.app'
    if run(['ditto', src, APP], timeout=300)[0] != 0:
        run(['sudo', 'ditto', src, APP], timeout=300)
    if variant != 'build':
        run(['hdiutil', 'detach', 'mnt'], timeout=120)
    run(['sudo', os.path.dirname(EXE) + '/service', '--write-plists'], timeout=30)
    daemon, agent = '/Library/LaunchDaemons/%s.plist' % DAEMON, '/Library/LaunchAgents/%s.plist' % AGENT
    if not (os.path.exists(daemon) and os.path.exists(agent)):
        return False
    run(['sudo', 'launchctl', 'bootstrap', 'system', daemon])
    run(['launchctl', 'bootstrap', 'gui/%d' % UID, agent])
    return os.path.exists(EXE)


def stop_device():
    if WIN:
        run(['sc', 'stop', 'RustDesk'], timeout=60)
        t = time.time()
        while time.time() - t < 60 and svc_state() != 'STOPPED':
            time.sleep(1)
    else:
        run(['launchctl', 'bootout', 'gui/%d/%s' % (UID, AGENT)])
        time.sleep(3)


def start_device():
    if WIN:
        run(['sc', 'start', 'RustDesk'], timeout=60)
        return
    for _ in range(4):
        if run(['launchctl', 'bootstrap', 'gui/%d' % UID, '/Library/LaunchAgents/%s.plist' % AGENT])[0] == 0:
            return
        time.sleep(3)


def close_windows():
    """End the app processes of the signed-in user; the installed service keeps running."""
    if WIN:
        run(['powershell', '-NoProfile', '-Command',
             "Get-Process rustdesk -IncludeUserName -ErrorAction SilentlyContinue"
             " | Where-Object { $_.UserName -and $_.UserName -notmatch 'SYSTEM' }"
             " | ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }"], timeout=60)
        return
    out = subprocess.run(['ps', '-axo', 'pid=,command='], stdout=subprocess.PIPE).stdout.decode('utf-8', 'replace')
    for line in out.splitlines():
        pid, _, cmd = line.strip().partition(' ')
        if '/Contents/MacOS/RustDesk' in cmd and not re.search(r'--(service|server|tray)', cmd):
            try:
                os.kill(int(pid), signal.SIGKILL)
            except (OSError, ValueError):
                pass


def session(tag, wait, hold):
    """Open a session to the test peer. Returns the seconds until the connection and until the first frame."""
    t0 = time.time()
    with open(os.path.join(SEALED, 'session-%s.out' % tag), 'wb') as o:
        subprocess.Popen([EXE, '--connect', S.peer, '--password', S.pw], stdin=subprocess.DEVNULL, stdout=o, stderr=subprocess.STDOUT)
    est = frm = None
    while time.time() - t0 < wait and frm is None:
        time.sleep(1)
        for ts, _, line in log_lines([USER_LOG, SVC_LOG], t0):
            if est is None and 'used to establish' in line:
                est = ts - t0
            if frm is None and 'first video frame' in line:
                frm = ts - t0
    time.sleep(hold)
    shot('session-' + tag)
    det('session %s: connection %s, first frame %s; log lines of the app since its start:' % (tag, est, frm))
    for ts, f, line in log_lines([USER_LOG], t0):
        det('    %s | %s' % (f, line))
    close_windows()
    time.sleep(2)
    return est, frm


def secs(v):
    return 'not seen' if v is None else 'in %.1f s' % v


def other_key_steps(cur):
    """The same commands with another key value in the settings. Nothing here decides the job result."""
    opt_set('key', S.alt)
    time.sleep(3)
    det('other key: key option now equals the other key: %s' % (opt_get('key') == S.alt))
    cand = new_id()
    hide(cand)
    t = time.time()
    rc, out, err = app(['--set-id', cand], root=True, timeout=90)
    det('other key: set-id %s -> printed %r in %.1f s' % (cand, last_line(out), time.time() - t))
    time.sleep(5)
    after = get_id()
    det('other key: id after the command %s (kept: %s); server says the candidate is online: %s; the kept id is online: %s'
        % (after, after == cur, is_online(cand), is_online(cur)))
    if after and after != cur:
        cur = after
    est, frm = session('other-key', 25, 2)
    det('other key: session connection %s, first frame %s' % (secs(est), secs(frm)))
    stop_device()
    det('other key: stopped; server says offline %s' % secs(wait_state(cur, False, 90)))
    t = time.time()
    start_device()
    seen = wait_state(cur, True, 45)
    det('other key: started with the other key; server says online within 45 s: %s' % secs(seen))
    for ts, f, line in log_lines([SVC_LOG] if WIN else [USER_LOG], t):
        det('    %s | %s' % (f, line))


def main():
    global PUBDIR, SEALED, PUB, DET
    secret, variant, pkg, PUBDIR, SEALED = sys.argv[1:6]
    os.makedirs(PUBDIR, exist_ok=True)
    os.makedirs(SEALED, exist_ok=True)
    PUB = open(os.path.join(PUBDIR, 'timeline.txt'), 'w')
    DET = open(os.path.join(SEALED, 'details.txt'), 'w', encoding='utf-8')
    with open(secret, encoding='utf-8', errors='replace') as f:
        v = [l.strip() for l in f.read().replace('\r', '').split('\n') if l.strip()]
    S.ip, S.port, S.key, S.alt, S.peer, S.pw, S.token = v[0], int(v[1]), v[2], v[3], v[4], v[5], v[6]
    S.hide = []
    for x in (S.ip, S.key, S.alt, S.peer, S.pw, S.token):
        hide(x)

    if not hosts():
        check('setup', False, 'the test server name does not resolve')
        return
    write_settings()
    ok = install(variant, pkg)
    check('install', ok, 'package installed and its service started' if ok else 'not installed')
    if not ok:
        return
    pub('package: %s, version %s, built %s, core library sha256 %s'
        % (variant, last_line(app(['--version'])[1]), last_line(app(['--build-date'])[1]), sha256(CORE)))

    cur, t = wait_registered(120)
    want = {'custom-rendezvous-server': '%s:%d' % (ALIAS, S.port), 'api-server': 'http://%s:%d' % (ALIAS, S.port - 2),
            'key': S.key, 'disable-udp': 'Y'}
    got = {k: opt_get(k) for k in want}
    det('settings read back through the command line: %s' % {k: got[k] == want[k] for k in want})
    if got != want:
        for k in want:
            opt_set(k, want[k])
        pub('settings: written through the command line after the install')
        stop_device()
        start_device()
        cur, t = wait_registered(120)
    else:
        pub('settings: as written before the install')
    det('first start: id %s, online %s' % (cur, secs(t)))
    check('register (first start)', t is not None, 'the server says the device is online' if t is not None else 'not online within 120 s')

    stop_device()
    off = wait_state(cur, False, 90)
    t0 = time.time()
    start_device()
    cur2, t = wait_registered(120)
    det('restart: id %s (same: %s), offline %s, online %s' % (cur2, cur2 == cur, secs(off), secs(t)))
    for ts, f, line in log_lines([SVC_LOG] if WIN else [USER_LOG], t0):
        det('    %s | %s' % (f, line))
    check('register (stop, start)', off is not None and t is not None and cur2 == cur,
          'after the stop offline %s, after the start online %s' % (secs(off), secs(t)))
    cur = cur2 or cur

    target = new_id()
    hide(target)
    t0 = time.time()
    rc, out, err = app(['--set-id', target], root=True, timeout=90)
    printed, took = last_line(out), time.time() - t0
    det('set-id %s -> printed %r in %.1f s' % (target, printed, took))
    changed = wait_state(target, True, 90) if printed == 'Done!' else None
    now = get_id()
    det('set-id: id now %s (changed: %s); new id online %s; server says the old id is online: %s'
        % (now, now == target, secs(changed), is_online(cur)))
    check('set-id', printed == 'Done!' and now == target and changed is not None,
          'printed Done!: %s (%.1f s), id changed: %s, new id online %s'
          % ('yes' if printed == 'Done!' else 'no', took, 'yes' if now == target else 'no', secs(changed)))
    if now == target:
        cur = target

    est, frm = session('main', 60, 3)
    check('connect', frm is not None, 'connection %s, first frame %s' % (secs(est), secs(frm)))

    try:
        other_key_steps(cur)
        pub('other-key steps: recorded')
    except Exception:
        det(traceback.format_exc())
        pub('other-key steps: stopped early')
    try:
        opt_set('key', S.key)
        stop_device()
        start_device()
        back, t = wait_registered(120)
        det('restore: id %s, online %s' % (back, secs(t)))
        pub('restore: online %s' % secs(t))
    except Exception:
        det(traceback.format_exc())
    det('settings at the end: %s' % {k: opt_get(k) == want[k] for k in want})


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        FAILED.append('script')
        if DET:
            det(traceback.format_exc())
        print('script stopped: %s' % type(e).__name__, flush=True)
    try:
        copy_logs()
    except Exception as e:
        print('logs not copied: %s' % type(e).__name__, flush=True)
    if PUB:
        pub('result: %s' % ('PASS' if not FAILED else 'FAIL (%s)' % ', '.join(FAILED)))
    sys.exit(1 if FAILED else 0)
