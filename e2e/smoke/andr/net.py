"""What the test asks the rendezvous server, and a count of the packets exchanged with it."""
import re
import socket
import struct
import subprocess
import time


def _varint(n):
    out = b''
    while True:
        b = n & 0x7f
        n >>= 7
        if n:
            out += bytes([b | 0x80])
        else:
            return out + bytes([b])


def _field(num, data):
    if isinstance(data, str):
        data = data.encode()
    return _varint(num << 3 | 2) + _varint(len(data)) + data


def _frame(data):
    n = len(data)
    if n <= 0x3f:
        return bytes([n << 2]) + data
    if n <= 0x3fff:
        return struct.pack('<H', n << 2 | 1) + data
    v = n << 2 | 2
    return struct.pack('<H', v & 0xffff) + bytes([v >> 16]) + data


def _exact(s, n):
    b = b''
    while len(b) < n:
        c = s.recv(n - len(b))
        if not c:
            raise EOFError
        b += c
    return b


def _rv(data, i):
    n = shift = 0
    while True:
        b = data[i]
        i += 1
        n |= (b & 0x7f) << shift
        shift += 7
        if not b & 0x80:
            return n, i


def _parse(data):
    i, out = 0, {}
    while i < len(data):
        k, i = _rv(data, i)
        if k & 7 == 0:
            v, i = _rv(data, i)
        elif k & 7 == 2:
            ln, i = _rv(data, i)
            v, i = data[i:i + ln], i + ln
        else:
            raise ValueError('wire type %d' % (k & 7))
        out.setdefault(k >> 3, []).append(v)
    return out


def online(host, port, ids):
    """Whether the server lists each ID as online; None when it could not be asked."""
    try:
        s = socket.create_connection((host, port), timeout=8)
        s.settimeout(8)
        s.sendall(_frame(_field(23, _field(1, 'watcher') + b''.join(_field(2, x) for x in ids))))
        first = _exact(s, 1)[0]
        head = bytes([first]) + _exact(s, first & 3)
        resp = _parse(_exact(s, int.from_bytes(head, 'little') >> 2))
        s.close()
    except (OSError, EOFError, ValueError, IndexError):
        return None
    states = _parse(resp[24][0]).get(1, [b''])[0] if 24 in resp else b''
    return [bool(states[i // 8] >> (7 - i % 8) & 1) if i // 8 < len(states) else False for i in range(len(ids))]


class Capture:
    """The packets between this machine and the server's rendezvous ports, kept as a pcap file."""

    def __init__(self, host, port, pcap):
        self.host, self.port, self.pcap = host, port, pcap
        dev = subprocess.run(['ip', '-o', 'route', 'get', host], capture_output=True, text=True).stdout
        m = re.search(r' dev (\S+)', dev)
        self.p = subprocess.Popen(
            ['sudo', 'tcpdump', '-Z', 'root', '-i', m.group(1) if m else 'any', '-U', '-w', pcap,
             'host %s and (port %d or port %d)' % (host, port, port - 1)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(3)

    def stop(self):
        subprocess.run(['sudo', 'pkill', '-INT', '-x', 'tcpdump'])
        try:
            self.p.wait(15)
        except subprocess.TimeoutExpired:
            self.p.kill()
        subprocess.run(['sudo', 'chmod', '644', self.pcap])
        text = subprocess.run(['tcpdump', '-nn', '-r', self.pcap], capture_output=True, text=True, errors='replace').stdout
        to = '> %s.%d:' % (self.host, self.port)
        back = '%s.%d >' % (self.host, self.port)
        return {
            'udp_out': sum(1 for l in text.splitlines() if to in l and ' UDP' in l),
            'udp_in': sum(1 for l in text.splitlines() if back in l and ' UDP' in l),
            'tcp_opened': sum(1 for l in text.splitlines() if to in l and 'Flags [S]' in l),
        }
