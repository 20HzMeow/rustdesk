#!/usr/bin/env python3
"""Smoke test of the Android app on an emulator: the app as a device at a test server, a change of
its ID through the app's own dialog, and the app as a controller of a Linux device.

  run.py <secret.txt> <apk> <out dir> <label>

secret.txt: server address, main port, server key, the Linux device's password and ID, an account
token. Nothing of it, and no ID, is printed or kept in <out dir>; screenshots, UI dumps, captures
and the device log go to <out dir>-raw, which leaves the runner only sealed.
"""
import base64
import os
import random
import re
import struct
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from net import Capture, online
from ui import center, label, nodes

IP, PORT, KEY, PEER_PW, PEER_ID, TOKEN = open(sys.argv[1]).read().split()[:6]
PORT = int(PORT)
APK, OUT, NAME = os.path.abspath(sys.argv[2]), os.path.abspath(sys.argv[3]), sys.argv[4]
RAW = OUT + '-raw'
PKG = 'com.carriez.flutter_hbb'
DATA = '/data/user/0/%s/app_flutter' % PKG
OTHER_KEY = base64.b64encode(os.urandom(32)).decode()
SECRETS = {IP, KEY, PEER_PW, PEER_ID, TOKEN, OTHER_KEY}
for d in (OUT, RAW):
    os.makedirs(d, exist_ok=True)
T0 = time.time()
FAILS = []
STEP = 0


def scrub(text):
    for s in sorted(SECRETS, key=len, reverse=True):
        if not s:
            continue
        text = text.replace(s, '<redacted>')
        if s.isdigit():
            text = re.sub(r'\s*'.join(s), '<redacted>', text)
    return text


def log(msg):
    line = scrub('%7.1f %s' % (time.time() - T0, msg))
    print(line, flush=True)
    with open(os.path.join(OUT, 'timeline.txt'), 'a') as f:
        f.write(line + '\n')


def check(name, ok, detail=''):
    log('%s %s%s' % ('PASS' if ok else 'FAIL', name, ' - ' + detail if detail else ''))
    if not ok:
        FAILS.append(name)


def adb(*args, timeout=120):
    try:
        return subprocess.run(('adb',) + args, capture_output=True, text=True, errors='replace', timeout=timeout).stdout
    except subprocess.TimeoutExpired:
        return ''


def sh(cmd, timeout=120):
    return adb('shell', cmd, timeout=timeout)


def dump(tries=3):
    xml = os.path.join(RAW, 'cur.xml')
    for _ in range(tries):
        if os.path.exists(xml):
            os.remove(xml)
        sh('uiautomator dump /sdcard/ui.xml', timeout=40)
        adb('pull', '/sdcard/ui.xml', xml, timeout=40)
        try:
            return nodes(xml)
        except Exception:
            time.sleep(1)
    return []


def keep(ns, tag):
    """The screen and its labels, for the sealed archive only."""
    global STEP
    STEP += 1
    base = os.path.join(RAW, '%02d-%s' % (STEP, tag))
    with open(base + '.txt', 'w') as f:
        for n in ns:
            f.write('%s click=%d en=%d %s "%s"%s\n' % (n['b'], n['click'], n['enabled'], n['cls'].split('.')[-1], label(n),
                                                      ' hint="%s"' % n['hint'] if n['hint'] else ''))
    with open(base + '.png', 'wb') as f:
        f.write(subprocess.run(['adb', 'exec-out', 'screencap', '-p'], capture_output=True, timeout=60).stdout)


def keep_log(tag):
    with open(os.path.join(RAW, tag + '-logcat.txt'), 'w') as f:
        f.write(adb('logcat', '-d', timeout=180))
    # A release build logs to files of its own, not to the system log: in its data directory until a
    # log folder is granted at the first start, in that folder afterwards.
    files = sh("find /data/media/0 /data/user/0/%s -type f \\( -name '*.log' -o -name 'rustdesk-*.txt' \\) 2>/dev/null"
               " | grep -i -e rustdesk -e %s" % (PKG, PKG)).split()
    with open(os.path.join(RAW, tag + '-applog.txt'), 'w') as f:
        for path in files:
            f.write('##### %s\n%s\n' % (path, sh("cat '%s'" % path, timeout=60)))
    log('  %s: %d log files of the app kept' % (tag, len(files)))


def remote_screen():
    """Whether the session page is up with its toolbar, and how much of the screen above it is bright."""
    ns = dump(1)
    if not ns:
        return False, 0
    h = max(n['b'][3] for n in ns)
    bar = [n for n in ns if n['click'] and not label(n) and n['b'][1] > h * 0.9]
    if len(bar) < 4 or any(label(n) for n in ns):
        return False, 0
    raw = subprocess.run(['adb', 'exec-out', 'screencap'], capture_output=True, timeout=60).stdout
    w, h = struct.unpack('<II', raw[:8])
    px = raw[len(raw) - w * h * 4:]
    bright = 0
    for y in range(int(h * 0.1), int(h * 0.9), 4):
        row = px[y * w * 4:(y + 1) * w * 4]
        bright += sum(1 for x in range(0, len(row), 16) if row[x] > 200 and row[x + 1] > 200 and row[x + 2] > 200)
    return True, bright


def find(ns, rx, lowest=False):
    hits = [n for n in ns if n['enabled'] and re.search(rx, label(n))]
    if not hits:
        return None
    return center(max(hits, key=lambda n: n['b'][1]) if lowest else hits[0])


def tap(xy):
    sh('input tap %d %d' % xy)


# What a first start of the service asks, in the order to answer when several show. A capture
# request offers "A single app" first; "Start" is there only once "Entire screen" is chosen.
ANSWERS = [r'^I Agree$', r'^Choose folder$', r'^USE THIS FOLDER$', r'^(ALLOW|Allow)$', r'^Skip$', r'^(Start now|Start)$',
           r'^Entire screen$', r'^A single app$', r'^(OK|Ok)$', r'^(Wait|Got it|Accept|Continue|While using the app)$']


def launch(tag):
    sh('monkey -p %s -c android.intent.category.LAUNCHER 1' % PKG)
    time.sleep(15)
    ns = dump()
    keep(ns, tag + '-launch')
    if find(ns, r'^Close app$'):
        tap(find(ns, r'^Close app$'))
        time.sleep(8)


def start_service(tag):
    sh('monkey -p %s -c android.intent.category.LAUNCHER 1' % PKG)
    time.sleep(12)
    end = time.time() + 240
    running = 0
    while time.time() < end:
        ns = dump()
        labels = [label(n) for n in ns]
        if any("Launcher isn't responding" in l for l in labels) and find(ns, r'^Close app$'):
            log('  %s: closing the launcher, which is not responding' % tag)
            tap(find(ns, r'^Close app$'))
            time.sleep(8)
            continue
        on = any(re.search(r'^Stop service$', l) for l in labels)
        hit = next((rx for rx in ANSWERS if find(ns, rx)), None)
        if on and not hit:
            running += 1
            if running >= 2:
                keep(ns, tag + '-running')
                return True
            time.sleep(2)
            continue
        if hit:
            log('  %s: answering "%s"' % (tag, [l for l in labels if re.search(hit, l)][0]))
            keep(ns, tag + '-dialog')
            tap(find(ns, hit))
        elif find(ns, r'^Start service$'):
            log('  %s: Start service' % tag)
            keep(ns, tag + '-start')
            tap(find(ns, r'^Start service$'))
        elif find(ns, r'^Share screen', lowest=True):
            tap(find(ns, r'^Share screen', lowest=True))
        else:
            keep(ns, tag + '-unknown')
            # A Settings page the app opened: back to the app. Any other screen is left alone.
            if 'com.android.settings' in sh('dumpsys window | grep mCurrentFocus'):
                sh('input keyevent 4')
        time.sleep(3)
    keep(dump(), tag + '-timeout')
    return False


def put(name, text):
    local = os.path.join(RAW, 'push-' + name)
    with open(local, 'w', newline='\n') as f:
        f.write(text)
    adb('push', local, '/data/local/tmp/' + name)
    os.remove(local)
    u = sh('stat -c %%u /data/user/0/%s' % PKG).strip()
    sh('cp /data/local/tmp/%s %s/%s && rm /data/local/tmp/%s && chown %s:%s %s/%s && chmod 600 %s/%s && restorecon %s/%s'
       % (name, DATA, name, name, u, u, DATA, name, DATA, name, DATA, name))


def settings(key, udp):
    opts = {'custom-rendezvous-server': '%s:%d' % (IP, PORT), 'relay-server': '%s:%d' % (IP, PORT + 1),
            'api-server': 'http://%s:%d' % (IP, PORT - 2), 'key': key,
            'enable-lan-discovery': 'N', 'enable-check-update': 'N'}
    if not udp:
        opts['disable-udp'] = 'Y'
    put('RustDesk2.toml', "rendezvous_server = ''\nnat_type = 0\nserial = 0\n\n[options]\n"
        + ''.join("%s = '%s'\n" % kv for kv in opts.items()))
    log('  settings written: %s' % ('yes' if 'custom-rendezvous-server' in sh('cat %s/RustDesk2.toml' % DATA) else 'NO'))


def set_account():
    lines = [l for l in sh('cat %s/RustDesk_local.toml 2>/dev/null' % DATA).splitlines() if not l.startswith('access_token')]
    if '[options]' in lines:
        lines.insert(lines.index('[options]') + 1, "access_token = '%s'" % TOKEN)
    else:
        lines += ['', '[options]', "access_token = '%s'" % TOKEN]
    put('RustDesk_local.toml', '\n'.join(lines) + '\n')


def has_account():
    return ("access_token = '%s'" % TOKEN) in sh('cat %s/RustDesk_local.toml 2>/dev/null' % DATA)


def my_id():
    for n in dump():
        lines = [l.strip() for l in label(n).split('\n')]
        if 'ID' in lines[:-1]:
            v = lines[lines.index('ID') + 1].replace(' ', '')
            if re.fullmatch(r'[\w-]{6,16}', v):
                SECRETS.add(v)
                return v
    m = re.search(r"^id = '([\w-]{6,16})'", sh('cat %s/RustDesk.toml' % DATA), re.M)
    if m:
        SECRETS.add(m.group(1))
    return m.group(1) if m else ''


def listed(*ids):
    return online(IP, PORT - 1, list(ids))


def wait_for(cond, secs, step=3):
    """Seconds until cond() held, or None."""
    start = time.time()
    while time.time() - start < secs:
        if cond():
            return int(time.time() - start)
        time.sleep(step)
    return None


def restart(key, udp, tag, service=True):
    sh('am force-stop ' + PKG)
    stopped = time.time()
    time.sleep(2)
    settings(key, udp)
    sh('logcat -c')
    cap = Capture(IP, PORT, os.path.join(RAW, tag + '.pcap'))
    up = start_service(tag) if service else launch(tag)
    return cap, up, stopped


def packets(tag, cap):
    c = cap.stop()
    log('%s: packets with the main port: %d UDP sent, %d UDP received; TCP connections opened: %d'
        % (tag, c['udp_out'], c['udp_in'], c['tcp_opened']))
    return c


def menu_button(ns):
    w = max(n['b'][2] for n in ns)
    h = max(n['b'][3] for n in ns)
    top = [n for n in ns if n['click'] and n['enabled'] and not label(n)
           and center(n)[0] > w * 0.8 and center(n)[1] < h * 0.15]
    return center(max(top, key=lambda n: n['b'][0])) if top else (w - 66, int(h * 0.084))


def said_by(n):
    return ' / '.join(t for t in (label(n), n['hint']) if t)


def change_id(new, tag):
    """Ask for the ID `new` in the app's dialog. Returns what happened and any text the dialog added."""
    ns = dump()
    keep(ns, tag + '-page')
    if not ns:
        return 'no screen', ''
    tap(menu_button(ns))
    time.sleep(2)
    ns = dump()
    keep(ns, tag + '-menu')
    item = next((n for n in ns if label(n) == 'Change ID'), None)
    if not item:
        return 'no menu entry', ''
    if not item['enabled']:
        sh('input keyevent 4')
        return 'entry disabled', ''
    tap(center(item))
    time.sleep(3)
    before = []
    for attempt in range(3):
        ns = dump()
        ed = next((n for n in ns if n['cls'].endswith('EditText')), None)
        if not ed:
            keep(ns, tag + '-nodialog')
            return 'no dialog', ''
        tap(center(ed))
        time.sleep(1)
        if attempt:
            sh('input keyevent 123')
            sh('input keyevent ' + ' '.join(['67'] * 20))
        sh('input text %s' % new)
        time.sleep(2)
        before = dump()
        ed = next((n for n in before if n['cls'].endswith('EditText')), None)
        if ed is None or new in label(ed):
            break
    keep(before, tag + '-typed')
    ok = find(before, r'^OK$', lowest=True)
    if not ok:
        return 'no OK button', ''
    known = set(said_by(n) for n in before)
    tap(ok)
    end = time.time() + 50
    last = None
    while time.time() < end:
        time.sleep(2)
        ns = dump()
        if not ns:
            continue
        if not any(n['cls'].endswith('EditText') for n in ns):
            keep(ns, tag + '-closed')
            return 'closed', ''
        added = [said_by(n) for n in ns if said_by(n) and said_by(n) not in known]
        if added and added == last:
            keep(ns, tag + '-message')
            cancel = find(ns, r'^Cancel$', lowest=True)
            if cancel:
                tap(cancel)
                time.sleep(2)
            return 'message', ' | '.join(added)
        last = added
    ns = dump()
    keep(ns, tag + '-timeout')
    cancel = find(ns, r'^Cancel$', lowest=True)
    if cancel:
        tap(cancel)
    return 'no answer', ''


def new_id():
    v = 'smk%07d' % random.SystemRandom().randrange(10 ** 7)
    SECRETS.add(v)
    return v


def fact(key, value):
    with open(os.path.join(RAW, 'facts.txt'), 'a') as f:
        f.write('%s=%s\n' % (key, value))


def said(tag, res, msg):
    with open(os.path.join(RAW, tag + '-dialog.txt'), 'w') as f:
        f.write('%s\n%s\n' % (res, msg))
    log('%s: the dialog: %s%s' % (tag, res, ', with a text of %d characters' % len(msg) if msg else ''))


adb('wait-for-device')
log('%s: Android %s, API %s, %s; start %s UTC' % (NAME, sh('getprop ro.build.version.release').strip(),
                                                 sh('getprop ro.build.version.sdk').strip(),
                                                 sh('getprop ro.product.cpu.abi').strip(),
                                                 time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime())))
sh('settings put secure immersive_mode_confirmations confirmed')
adb('root')
time.sleep(3)
adb('wait-for-device')
adb('logcat', '-G', '16M')
# The launcher of a just-booted emulator stalls under load; let it settle before anything starts.
time.sleep(45)
log('install: %s' % adb('install', '-r', APK, timeout=300).strip().splitlines()[-1:])
log('app version: %s' % ' '.join(re.findall(r'versionName=\S+', sh('dumpsys package %s' % PKG))[:1]))
# Granted here, so the start asks for neither: the overlay one opens a Settings page.
for grant in ('pm grant %s android.permission.POST_NOTIFICATIONS', 'appops set %s SYSTEM_ALERT_WINDOW allow',
              'appops set %s PROJECT_MEDIA allow'):
    sh(grant % PKG)
# A first start makes the data directory; the settings go in before the service ever runs.
launch('first')
check('the server lists the Linux device as online', listed(PEER_ID) == [True])

log('--- A: the device at the server, UDP off')
cap, up, _ = restart(KEY, False, 'A')
check('A: the service started', up)
id0 = my_id()
fact('id0', id0)
check('A: the device has an ID', bool(id0))
secs = wait_for(lambda: listed(id0) == [True], 90) if id0 else None
check('A: the server lists the device as online', secs is not None, 'after %s s' % secs if secs is not None else 'not within 90 s')
time.sleep(10)
c = packets('A', cap)
check('A: no UDP datagram went to the main port', c['udp_out'] == 0)
check('A: TCP connections to the main port', c['tcp_opened'] >= 1)
keep_log('A')

log('--- B: change of ID')
cap = Capture(IP, PORT, os.path.join(RAW, 'B.pcap'))
want = new_id()
fact('id_want', want)
res, msg = change_id(want, 'B')
said('B', res, msg)
check('B: the dialog closed', res == 'closed')
secs = wait_for(lambda: listed(id0, want) == [False, True], 90)
check('B: the server lists the new ID and no longer the old one', secs is not None,
      'after %s s' % secs if secs is not None else 'old, new = %s' % listed(id0, want))
id1 = my_id()
fact('id1', id1)
check('B: the app shows the new ID', id1 == want)
packets('B', cap)
keep_log('B')

log('--- C: a key that is not the server\'s, UDP off')
cap, up, stopped = restart(OTHER_KEY, False, 'C')
check('C: the service started', up)
idc = my_id()
fact('idc', idc)
# The server keeps listing an ID for a while after its last registration.
while time.time() - stopped < 80:
    time.sleep(3)
log('C: the app shows %s' % ('the ID of B' if idc == id1 else 'another ID'))
check('C: the server does not list the device', bool(idc) and listed(idc) == [False])
packets('C', cap)
keep_log('C')

log('--- D: the same key, UDP on; change of ID')
cap, up, _ = restart(OTHER_KEY, True, 'D')
check('D: the service started', up)
idd = my_id()
fact('idd', idd)
secs = wait_for(lambda: listed(idd) == [True], 90) if idd else None
log('D: the server lists the device as online: %s' % ('after %s s' % secs if secs is not None else 'not within 90 s'))
want2 = new_id()
fact('id_want2', want2)
res, msg = change_id(want2, 'D')
said('D', res, msg)
time.sleep(25)
ide = my_id()
fact('ide', ide)
after = listed(idd, want2)
log('D: afterwards the app shows %s; the server lists old, new = %s'
    % ('the ID it had' if ide == idd else 'the new ID' if ide == want2 else 'another ID', after))
if NAME == 'pr':
    check('D: the dialog shows a message', res == 'message')
    check('D: the ID is unchanged and still listed', bool(idd) and ide == idd and after == [True, False])
packets('D', cap)
keep_log('D')

log('--- E: the app as a controller, with an account')
sh('am force-stop ' + PKG)
time.sleep(2)
settings(KEY, True)
set_account()
sh('logcat -c')
cap = Capture(IP, PORT, os.path.join(RAW, 'E.pcap'))
launch('E')
time.sleep(10)
check('E: the account is still set after the start', has_account())
log('E: connecting at %s UTC' % time.strftime('%H:%M:%S', time.gmtime()))
fact('connect_utc', time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime()))
sh("am start -a android.intent.action.VIEW -d 'rustdesk://connection/new/%s?password=%s'" % (PEER_ID, PEER_PW))
# The Linux device shows a terminal with a white background; a session that draws it has bright pixels.
shown = [0]


def drawn():
    page, shown[0] = remote_screen()
    return page and shown[0] >= 300


secs = wait_for(drawn, 90)
check('E: the session page shows the remote screen', secs is not None,
      'after %s s, %d bright samples' % (secs, shown[0]) if secs is not None else 'not within 90 s')
fact('session_utc', time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime()))
time.sleep(5)
keep(dump(1), 'E-session')
time.sleep(6)
packets('E', cap)
keep_log('E')
sh('am force-stop ' + PKG)

log('%d checks failed%s' % (len(FAILS), ': ' + '; '.join(FAILS) if FAILS else ''))
sys.exit(1 if FAILS else 0)
