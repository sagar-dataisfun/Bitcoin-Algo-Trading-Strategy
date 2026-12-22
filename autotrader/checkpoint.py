"""Small RESP2 client for the private Render Key Value network only."""
import socket
import uuid
import zlib

# A stale process during a rolling deploy must never overwrite a newer ledger.
CAS = b"""local old=redis.call('get',KEYS[1])
if (old and string.sub(old,1,32)~=ARGV[1]) or (not old and ARGV[1]~='') then return 0 end
redis.call('set',KEYS[1],ARGV[2])
return 1"""


class Checkpoint:
    def __init__(self, host):
        self.host = host
        self.key = b'btc:paper:v1'
        self.version = b''

    def request(self, *args):
        packet = b'*%d\r\n' % len(args) + b''.join(
            b'$%d\r\n' % len(x) + x + b'\r\n' for x in args)
        with socket.create_connection((self.host, 6379), timeout=3) as sock:
            sock.sendall(packet)
            with sock.makefile('rb') as stream:
                line = stream.readline(256)
                if line == b'$-1\r\n':
                    return None
                if line == b':1\r\n':
                    return True
                if line == b':0\r\n':
                    raise RuntimeError('Checkpoint changed. Restart to reload the ledger.')
                if line.startswith(b'$') and 32 < int(line[1:]) <= 16000000:
                    size = int(line[1:])
                    data = stream.read(size)
                    if len(data) == size and stream.read(2) == b'\r\n':
                        return data
                raise RuntimeError('Checkpoint protocol error')

    def read(self):
        data = self.request(b'GET', self.key)
        if data is None:
            return None
        self.version = data[:32]
        return zlib.decompress(data[32:]).decode()

    def write(self, raw):
        version = uuid.uuid4().hex.encode()
        self.request(b'EVAL', CAS, b'1', self.key, self.version,
                     version + zlib.compress(raw.encode()))
        self.version = version
