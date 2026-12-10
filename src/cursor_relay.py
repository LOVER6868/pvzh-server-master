"""Opt-in Casual relay with cursor acknowledgements and local poll wakeups."""
import hashlib
import hmac
import json
import os
import re
import time
from threading import Event, Lock

from utils import r

ENABLED = os.environ.get('PVZH_CURSOR_RELAY') == '1'
STOCK_WIN_REPORT = ENABLED and os.environ.get('PVZH_STOCK_WIN_REPORT') == '1'
_waiters = {}
_waiters_lock = Lock()

# Queue entries remain in Redis until the next request acknowledges the
# cursor. The recipient's own match hash holds the acknowledgement state.
_CHECK_SESSION = '''
if redis.call('HGET', KEYS[1], 'session') ~= ARGV[1] or
   redis.call('HGET', KEYS[2], 'session') ~= ARGV[1] then
    return {-1}
end
'''

_POLL = r.register_script('''
local own = redis.call('HMGET', KEYS[1], 'session', 'opponent', 'content',
                       'status', 'relay_ack', 'relay_offered')
local peer = redis.call('HMGET', KEYS[2], 'session', 'opponent', 'content', 'status')
local function active(status)
    return status == 'playing' or status == 'matched'
end
if own[1] ~= ARGV[1] or peer[1] ~= ARGV[1] or
   own[2] ~= ARGV[3] or peer[2] ~= ARGV[4] or
   own[3] ~= ARGV[5] or peer[3] ~= ARGV[5] or
   not active(own[4]) or not active(peer[4]) then
    return {-1}
end
local ack = tonumber(own[5]) or 0
local offered = own[6] == '1'
local cursor = tonumber(ARGV[2])
if cursor ~= ack and not (cursor == ack + 1 and offered) then
    return {-2}
end
if ARGV[6] == '1' then
    local ttl = tonumber(own[4] == 'playing' and ARGV[7] or ARGV[8])
    if redis.call('TTL', KEYS[1]) <= ttl - 15 then
        redis.call('EXPIRE', KEYS[1], ttl)
        redis.call('EXPIRE', KEYS[4], ARGV[9])
        redis.call('EXPIRE', KEYS[5], ARGV[9])
    end
end
if cursor == ack + 1 and offered then
    redis.call('LPOP', KEYS[3])
    ack = cursor
    offered = false
    redis.call('HSET', KEYS[1], 'relay_ack', ack, 'relay_offered', '0')
end
local head = redis.call('LINDEX', KEYS[3], 0)
if not head then
    return {0}
end
if not offered then
    redis.call('HSET', KEYS[1], 'relay_offered', '1')
end
return {1, head}
''')

_SEND = r.register_script(_CHECK_SESSION + '''
local id = ARGV[4]
if id ~= '' then
    local prior = redis.call('HGET', KEYS[4], id)
    if prior then
        if prior == ARGV[5] then return {2} end
        return {-3}
    end
end
if redis.call('LLEN', KEYS[3]) >= 256 then
    return {-2}
end
if ARGV[6] ~= '' and redis.call('HGET', KEYS[1], 'faction') == ARGV[6] then
    redis.call('SET', KEYS[6], ARGV[6], 'EX', ARGV[3], 'NX')
end
if ARGV[7] ~= '' then
    local size = redis.call('STRLEN', KEYS[7])
    if ARGV[7] == '!' or size + #ARGV[7] + 1 > 40000 then
        redis.call('SET', KEYS[7], '!', 'EX', ARGV[3])
    elseif size ~= 1 then
        redis.call('APPEND', KEYS[7], ARGV[7] .. string.char(10))
        redis.call('EXPIRE', KEYS[7], ARGV[3])
    end
end
redis.call('RPUSH', KEYS[3], ARGV[2])
redis.call('EXPIRE', KEYS[3], ARGV[3])
if id ~= '' then
    redis.call('HSET', KEYS[4], id, ARGV[5])
    if redis.call('RPUSH', KEYS[5], id) > 64 then
        redis.call('HDEL', KEYS[4], redis.call('LPOP', KEYS[5]))
    end
    redis.call('EXPIRE', KEYS[4], ARGV[3])
    redis.call('EXPIRE', KEYS[5], ARGV[3])
end
return {1}
''')


def stock_ticket(session, player_id):
    return hmac.new(session.encode(), player_id.encode(), hashlib.sha256).hexdigest()


def matches_stock_ticket(session, player_id, ticket):
    return (STOCK_WIN_REPORT and ticket.isascii()
            and hmac.compare_digest(stock_ticket(session, player_id), ticket))


def recent_play_keys(sender_key, session):
    prefix = f'{sender_key}:{session}'
    return prefix + ':recent-plays', prefix + ':recent-play-order'


def concession_key(session):
    return f'pvzh:relay:concession:{session}'


def accepted_concession(session):
    value = r.get(concession_key(session))
    return value.decode() if isinstance(value, bytes) else value


def command_key(session):
    return f'pvzh:relay:commands:{session}'


# Keep the existing 40 KB newline stream; slice inside Redis so repeated polls
# do not transfer the entire history over the external Redis connection.
_SLICE = None

def command_slice(session, after):
    global _SLICE
    if _SLICE is None:
        _SLICE=r.register_script('''
local value=redis.call('GET',KEYS[1])
if not value then return {1,0} end
if value == '!' then return {0,0} end
local after=tonumber(ARGV[1])
local total=0
local out={1,0}
for play in string.gmatch(value,'[^\\n]+') do
  total=total+1
  if total>after and total<=after+32 then table.insert(out,play) end
end
if total>2048 then return {0,total} end
out[2]=total
return out
''')
    out=_SLICE(keys=[command_key(session)],args=[after])
    return {'complete':bool(out[0]),'total':out[1],'plays':[v.decode('ascii') if isinstance(v,bytes) else v for v in out[2:]]}

def accepted_commands(session):
    value = r.get(command_key(session))
    if isinstance(value, bytes):
        value = value.decode('ascii')
    if value:
        plays = value.splitlines() if value != '!' else []
        complete = 0 < len(plays) <= 2048
        return {'complete': complete, 'plays': plays if complete else []}
    return None


def send(session, sender_key, recipient_key, queue, body, ttl, *, concession=None, capture=False):
    payload = json.dumps(body, separators=(',', ':'))
    play_id = body.get('playId')
    if isinstance(play_id, str) and play_id and len(play_id.encode('utf-8', 'surrogatepass')) <= 128:
        canonical = json.dumps(body, sort_keys=True, separators=(',', ':')).encode()
        fingerprint = hashlib.sha256(canonical).hexdigest()
    else:
        play_id, fingerprint = '', ''
    queues = [sender_key, recipient_key, queue, *recent_play_keys(sender_key, session),
              concession_key(session), command_key(session)]
    command = ''
    if capture:
        raw = body.get('p')
        command = raw if isinstance(raw, str) and re.fullmatch(r'[A-Za-z0-9+/]{1,1024}={0,2}', raw) else '!'
    # JSON quoting keeps even a malformed surrogate safely encodable by Redis.
    identifier = json.dumps(play_id) if play_id else ''
    code = _SEND(keys=queues, args=[session, payload, ttl, identifier, fingerprint, concession or '', command])[0]
    if code == 1:
        with _waiters_lock:
            for waiter in _waiters.get((session, recipient_key), ()):
                waiter.set()
    return code


def poll(session, recipient_keys, sender_key, cursor, *, sender_id, recipient_id, content,
         idle_ttl, join_ttl, data_ttl, wait_seconds=4):
    recipient_key, queue, selection, seed = recipient_keys
    key = (session, recipient_key)
    keys = [recipient_key, sender_key, queue, selection, seed]
    args = [session, cursor, sender_id, recipient_id, content, 1, idle_ttl, join_ttl, data_ttl]
    wake = Event()
    deadline = time.monotonic() + wait_seconds
    with _waiters_lock:
        _waiters.setdefault(key, set()).add(wake)
    try:
        while True:
            # Clear before the Redis read so any concurrent enqueue is
            # either visible to this read or recorded by the event.
            wake.clear()
            result = _POLL(keys=keys, args=args)
            args[5] = 0  # only check liveness on the request's first queue inspection
            if result[0]:
                return result
            remaining = deadline - time.monotonic()
            # An idle timeout has nothing new to read. An enqueue that races
            # the timeout remains durable for the client's next poll.
            if remaining <= 0 or not wake.wait(remaining):
                return result
    finally:
        with _waiters_lock:
            waiters = _waiters[key]
            waiters.discard(wake)
            if not waiters:
                del _waiters[key]
