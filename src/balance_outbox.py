"""Redis-backed handoff for finalized Casual balance summaries."""
import gzip
import json
import os
import logging
import time
from queue import Full, Queue
from threading import Lock, Thread

from redis.exceptions import RedisError
from utils import r

LIMIT = 256
MAX_BYTES = 56 * 1024
_KEYS = ('pvzh:balance:v1:records', 'pvzh:balance:v1:order')
_pending = Queue(maxsize=32)
_worker_lock = Lock()
_worker = None
_log = logging.getLogger(__name__)

_STORE = r.register_script('''
if redis.call('HEXISTS', KEYS[1], ARGV[1]) == 1 then
    return 1
end
if redis.call('ZCARD', KEYS[2]) >= tonumber(ARGV[4]) then
    return 0
end
local cap=tonumber(ARGV[5]) or 0
if cap>0 then
    local bytes=0
    for _,id in ipairs(redis.call('HKEYS',KEYS[1])) do
        bytes=bytes+redis.call('HSTRLEN',KEYS[1],id)
    end
    if bytes+#ARGV[2]>cap then return 0 end
end
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
redis.call('ZADD', KEYS[2], ARGV[3], ARGV[1])
return 1
''')

_READ = r.register_script('''
local ids = redis.call('ZRANGE', KEYS[2], 0, 7)
if #ids == 0 then return {} end
return redis.call('HMGET', KEYS[1], unpack(ids))
''')

_ACK = r.register_script('''
redis.call('ZREM', KEYS[2], ARGV[1])
return redis.call('HDEL', KEYS[1], ARGV[1])
''')


def budget():
    import cloud_resources
    if not cloud_resources.enabled():return LIMIT,0
    c=cloud_resources.config();return c['outboxRecords'],c['outboxBytes']

def _store(record):
    payload = json.dumps(record, separators=(',', ':'), ensure_ascii=True)
    if len(payload.encode()) > MAX_BYTES:
        _log.warning('Casual balance summary exceeds the storage limit')
        return
    for delay in (0, 1, 2, 4):
        if delay:
            time.sleep(delay)
        try:
            retention=int(os.environ.get('PVZH_BALANCE_RETENTION_SECONDS','0'))
            if retention>0:purge_before(time.time()-retention)
            accepted = _STORE(keys=_KEYS, args=[record['matchId'], gzip.compress(payload.encode(),compresslevel=6,mtime=0), record['finishedAt'], *budget()])
            if not accepted:
                _log.warning('Casual balance outbox full; dropping new summary')
            elif record.get('matchType')!='hybrid_test':
                # Ordinary native clients do not use this separate capture stream.
                # Private spectators may still need the completed native stream.
                # Retain the existing bounded Redis TTL rather than refreshing it.
                try:
                    import spectator
                    if not spectator.capture_enabled(record['matchId']):r.delete('pvzh:relay:commands:'+record['matchId'])
                except Exception:
                    # Preserve the stream if spectator state cannot be established.
                    pass
            # Hybrid Web clients still need the accepted stream after export;
            # its existing TTL handles cleanup after the final Web poll.
            return
        except RedisError:
            continue
    _log.error('Could not store Casual balance summary after retries')


def _write_pending():
    while True:
        record = _pending.get()
        try:
            _store(record)
        except Exception:
            _log.exception('Could not write queued Casual balance summary')
        finally:
            _pending.task_done()


def enqueue(record):
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = Thread(target=_write_pending, name='balance-outbox', daemon=True)
            _worker.start()
        try:
            _pending.put_nowait(record)
        except Full:
            _log.warning('Casual balance writer queue full; dropping new summary')


def decode(payload):
    if isinstance(payload,bytes) and payload.startswith(b'\x1f\x8b'):
        import io
        with gzip.GzipFile(fileobj=io.BytesIO(payload)) as stream: payload=stream.read(MAX_BYTES+1)
        if len(payload)>MAX_BYTES: raise ValueError('Oversized balance record')
    return json.loads(payload)


def read():
    return [decode(payload) for payload in _READ(keys=_KEYS) if payload is not None]


def acknowledge(match_id):
    _ACK(keys=_KEYS, args=[match_id])


def manifest():
    ids = r.zrange(_KEYS[1],0,7)
    return [{'matchId': i.decode() if isinstance(i,bytes) else i} for i in ids]


def get(match_id):
    raw = r.hget(_KEYS[0],match_id)
    return decode(raw) if raw is not None else None


def storage():
    limit,cap=budget()
    # MEMORY USAGE is optional on managed Redis; no HGETALL of replay payloads.
    try:allocated=r.memory_usage(_KEYS[0])
    except Exception:allocated=None
    return {'records':r.zcard(_KEYS[1]),'limit':limit,'maxRecordBytes':MAX_BYTES,'pending':_pending.qsize(),'allocatedBytes':allocated,'payloadBudgetBytes':cap or None}

# Explicit cleanup only; never discard undelivered matches automatically by default.
_PURGE = r.register_script('''
local ids=redis.call('ZRANGEBYSCORE',KEYS[2],'-inf',ARGV[1],'LIMIT',0,256)
for _,id in ipairs(ids) do
  redis.call('HDEL',KEYS[1],id)
  redis.call('ZREM',KEYS[2],id)
end
return #ids
''')

def purge_before(cutoff):
    return _PURGE(keys=_KEYS,args=[cutoff])


def publish_web_record(record):
    """Synchronous, idempotent durable handoff for a completed private web room.
    A full outbox leaves the room pending instead of silently dropping a record.
    """
    payload = json.dumps(record, separators=(',', ':'), ensure_ascii=True).encode()
    if len(payload) > MAX_BYTES:
        raise ValueError('Web Balance record exceeds storage limit')
    return bool(_STORE(keys=_KEYS, args=[record['matchId'], gzip.compress(payload,compresslevel=6,mtime=0), record['finishedAt'], *budget()]))
