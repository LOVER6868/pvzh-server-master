import hashlib
"""PvP initialization and message relay with bounded match lifetime."""
import json
import os
import time

from flask import Blueprint, g, request
from utils import get_id, make_entity_model, make_rng, ordered_selection_pool, mask, r
from content_gate import verify_content_header
import balance
from display_names import selection_names
import cursor_relay
from pvp_play_wire import conceding_faction
from matchmaking import (state, txt, MATCH_TTL, JOIN_TTL, GAME_IDLE_TTL,
                         LOCK_NAME, player_key, cleanup_session)

pvp = Blueprint('pvp', __name__, url_prefix='/pvp/v1')


def capture_response(payload, session):
    if session and os.environ.get('PVZH_LOCAL_OPENING_CAPTURE') == '1':
        return payload, 200, {'X-PvZH-Capture-Match': session}
    return payload



@pvp.before_request
def content_guard():
    if request.endpoint in ('pvp.player_pvp_data', 'pvp.history') or (request.endpoint or '').startswith('pvp.balance_'):
        return None
    return verify_content_header()


def failure(reason, status=400):
    return {'ty': 'MatchFailed', 'error': reason}, status


def pair(*, defer_peer_validation=False):
    pid = get_id()
    st = state(pid)
    if not st:
        from version_routes import selected
        return pid, None, None, bool(selected())  # scoped routes never use the unscoped fallback
    if (st.get('status') not in ('matched', 'playing') or
            st.get('content') != g.pvzh_content_digest):
        return pid, None, None, True
    other = st.get('opponent', '')
    session = st.get('session')
    if not other or not session:
        return pid, None, None, True
    if not defer_peer_validation:
        peer = state(other)
        if (peer.get('session') != session or peer.get('opponent') != pid or
                peer.get('content') != st['content'] or
                peer.get('status') not in ('matched', 'playing')):
            return pid, None, None, True
    g.pvzh_recorder_faction = st.get('faction')
    return pid, other, st['session'], True


# A poll may finish after cleanup and a rematch for the same persona.
# Check the session and refresh caller-owned keys in one Redis operation.
_TOUCH_CALLER = r.register_script('''
local fields = redis.call('HMGET', KEYS[1], 'session', 'status')
if fields[1] ~= ARGV[1] then
    return 0
end
local status = fields[2]
local ttl
if status == 'playing' then
    ttl = tonumber(ARGV[2])
elseif status == 'matched' then
    ttl = tonumber(ARGV[3])
else
    return 0
end
local interval = tonumber(ARGV[5])
if interval > 0 and redis.call('TTL', KEYS[1]) > ttl - interval then
    return 1
end
redis.call('EXPIRE', KEYS[1], ttl)
redis.call('EXPIRE', KEYS[2], ARGV[4])
redis.call('EXPIRE', KEYS[3], ARGV[4])
return 1
''')


def observe_recorder(session, faction=None):
    # No new identity/authentication rules. Internal hybrid Web calls are
    # identified by the existing server-side flag, never a client header.
    balance.observe_recorder(session, faction or getattr(g, 'pvzh_recorder_faction', None),
                             web=bool(getattr(g, 'pvzh_hybrid_web', False)))


def touch_caller(pid, session, min_interval=0):
    _TOUCH_CALLER(keys=[player_key(pid), pid + '-sd', pid + '-seed'],
                  args=[session, GAME_IDLE_TTL, JOIN_TTL, MATCH_TTL, min_interval])


@pvp.route('/initGame', methods=['POST'])
def init_game():
    pid, opponent, session, managed_match = pair()
    body = request.get_json(silent=True) or {}
    other = str(body.get('gi', ''))
    if managed_match and (not opponent or
            (opponent != other and not cursor_relay.matches_stock_ticket(session, pid, other))):
        return failure('Invalid match opponent or CardDataMismatch', 403)
    if not managed_match:
        import anonymous_matchmaking as A
        if A.virtual(pid) or A.virtual(other):return failure('Virtual opponent requires managed match',403)
        opponent = other
    if not pid or not opponent:
        return failure('No opponent', 403)
    sd1, sd2 = r.get(pid + '-sd'), r.get(opponent + '-sd')
    seed1, seed2 = r.get(pid + '-seed'), r.get(opponent + '-seed')
    if None in (sd1, sd2, seed1, seed2):
        return failure('Match initialization data missing or expired', 410)
    try:
        rng_seed = int(txt(seed1)) ^ int(txt(seed2))
        first, second = json.loads(sd1), json.loads(sd2)
        import hybrid_local
        hs=hybrid_local.room(session) if managed_match and hybrid_local.enabled() else None
        board=hybrid_local.board_for(hs) if hs and hs['id']==session else None
        entity = make_entity_model(first, second, board=board)
    except (ValueError, TypeError, KeyError) as exc:
        return failure('Cannot create initial game: ' + str(exc))
    # Preserve the exact wire initialization for opted-in Balance diagnostics.
    native_initial = {'entityModel': entity, 'rngSeedData': make_rng(rng_seed)}
    first_observer_init = False
    if managed_match:
        # Convert only THIS participant to 'playing'. The other side stays
        # 'matched' until its own /initGame, and will not be kept alive by us.
        with r.lock(LOCK_NAME, timeout=5, blocking_timeout=2):
            st = state(pid)
            peer = state(opponent)
            if (st.get('session') != session or peer.get('session') != session or
                    st.get('opponent') != opponent):
                return failure('Match ended during initialization', 410)
            first_observer_init = st.get('status') == 'matched' and peer.get('status') == 'matched'
            r.hset(player_key(pid), mapping={'status': 'playing', 'last_seen': str(time.time())})
            r.expire(player_key(pid), GAME_IDLE_TTL)
            replay_setup = {
                'version': 1, 'layout': 'casual-v1', 'seed': str(rng_seed & mask), 'offset': 0,
                'players': [{'faction': data['Faction'], 'heroId': data['HeroId'],
                             'deck': ordered_selection_pool(data, 'main'),
                             'powers': ordered_selection_pool(data, 'super')}
                            for data in (first, second)],
            }
            if st.get('match_type') != 'hybrid_test':
                admitted = g.pvzh_content_digest
                assumed = admitted.removeprefix('unverified:') if admitted.startswith('unverified:') else None
                ruleset = hashlib.sha256(admitted.encode()).hexdigest() if assumed else request.headers.get('X-PvZH-Content-SHA256', '')
                balance.start(session, first, second, ruleset, replay_setup=replay_setup,
                              match_type=st.get('match_type', 'casual'), assumed_card_data=assumed,
                              native_initial=native_initial)
            else:
                import hybrid_local
                hs=hybrid_local.room(session)
                if hs and hs['id']==session and hs.get('recordBalance') and not hs.get('practice') and not hs.get('balanceStarted'):
                    # Manual profiles are explicitly unverified. Do not label a catalog digest as native.
                    profile={k:hs.get(k) for k in ('profileId','profileLabel','versionId','identityKind','rulesetMode','digest')}
                    profile['fingerprintVerified']=bool(hs['candidate']['verified'])
                    profile['bot']=bool(hs.get('bot'));profile['anonymous']=bool(hs.get('anonymous'))
                    assumed = hs.get('unverifiedAndroidPoolFingerprint')
                    if not assumed and hs.get('unverifiedAndroidPool'):
                        assumed = hs['digest']
                    balance.start(session,first,second,hs['profileId'] or hs['digest'],replay_setup=replay_setup,
                                  match_type='hybrid_test',profile=profile,assumed_card_data=assumed,
                                  native_initial=native_initial)
                    balance.observe_recorder(session, hs.get('side'), web=True)
                    hs['balanceStarted']=True;hybrid_local.save(hs)
                hybrid_local.log('native_init',room=session,side=st['faction'],seed=str(rng_seed & mask))
            observe_recorder(session,st.get('faction'))
        touch_caller(pid, session)
    payload = {**native_initial,
               'ec': 'CgQgACgA', 'sc': '', 'tec': '', 'cec': 'EAE=',
               'ty': 'InitialGameState', 'plays': '{}', 'gst': '0'}
    if first_observer_init:
        try:
            import spectator
            from match_board import web_board
            spectator.track_native(session, pid, opponent, g.pvzh_content_digest, payload, board or web_board(), hs,
                                   names=selection_names(first, second))
        except Exception:
            # Observability must never prevent the match from starting.
            pass
    # Optional, non-authorizing link for MatchRecorder. Actual game RNG remains unchanged.
    if managed_match and session and request.headers.get('X-PvZH-MatchRecorder') and os.environ.get('PVZH_MATCH_RECORDER_REPORTS','1') != '0':
        payload['pvzhRecorderLink'] = session + ':' + str(rng_seed & mask)
    return capture_response(payload, session if managed_match else None)


def finish_balance(session, *, reason='client_completion', winner=None, conceded_by=None):
    commands = cursor_relay.accepted_commands(session) if cursor_relay.ENABLED and balance.enabled() else None
    if conceded_by in ('Plants', 'Zombies'):
        balance.finish(session, reason='client_concession', conceded_by=conceded_by, commands=commands)
    else:
        balance.finish(session, reason=reason, winner=winner, commands=commands)


def spectator_capture(session):
    try:
        import spectator
        return spectator.capture_enabled(session)
    except Exception:
        return False


def record_concession(pid, session, body):
    faction = conceding_faction(body.get('p'))
    if faction is None:
        return
    caller = state(pid)
    if (caller.get('session') == session and caller.get('status') == 'playing'
            and caller.get('faction') == faction):
        balance.finish(session, reason='client_concession', conceded_by=faction)


@pvp.route('/pvpSendUpdate', methods=['POST'])
def pvp_send_update():
    pid, opponent, session, managed_match = pair()
    body = request.get_json(silent=True) or {}
    recipient = str(body.get('gi', ''))
    if managed_match:
        if not opponent or (opponent != recipient and
                            not cursor_relay.matches_stock_ticket(session, pid, recipient)):
            return failure('Wrong recipient or CardDataMismatch', 403)
        recipient = opponent
    if not pid or not recipient:
        return failure('Invalid recipient', 400)
    if not managed_match:
        import anonymous_matchmaking as A
        if A.virtual(pid) or A.virtual(recipient):return failure('Virtual opponent requires managed match',403)
    if not managed_match and r.exists(pid + '-sd', recipient + '-sd') != 2:
        return failure('No active challenge', 403)
    queue = recipient + '-update'
    if managed_match and cursor_relay.ENABLED:
        concession = conceding_faction(body.get('p'))
        code = cursor_relay.send(session, player_key(pid), player_key(recipient),
                                 queue, body, MATCH_TTL, concession=concession, capture=(balance.enabled() and __import__('balance_recording').match_accepting(session)) or state(pid).get('match_type') == 'hybrid_test' or spectator_capture(session))
        if code == -1:
            return failure('Match ended before update was queued', 403)
        if code == -2:
            return failure('Recipient message queue full', 429)
        if code == -3:
            return failure('Play ID was already used for a different update', 409)
        touch_caller(pid, session, min_interval=15)
        observe_recorder(session)
        if code == 1 and state(pid).get('match_type') == 'hybrid_test':
            import hybrid_local
            hybrid_local.log('accepted_play',room=session,side=state(pid).get('faction'),playId=body.get('playId'),p=body.get('p'))
        if code == 1 and concession:
            # The relay stores the authenticated faction before exposing the move.
            accepted = cursor_relay.accepted_concession(session)
            if accepted:
                finish_balance(session, conceded_by=accepted)
        return capture_response({'ty': 'PlayResponse', 'p': 'Play'}, session if managed_match else None)
    if r.llen(queue) >= 256:
        return failure('Recipient message queue full', 429)
    r.rpush(queue, json.dumps(body, separators=(',', ':')))
    r.expire(queue, MATCH_TTL)
    if managed_match:
        touch_caller(pid, session)
        observe_recorder(session)
        record_concession(pid, session, body)
    return capture_response({'ty': 'PlayResponse', 'p': 'Play'}, session if managed_match else None)


@pvp.route('/pvpPoll', methods=['POST'])
def pvp_poll():
    pid, opponent, session, managed_match = pair(defer_peer_validation=cursor_relay.ENABLED)
    if managed_match and not opponent:
        return failure('No active match or CardDataMismatch', 403)
    if not pid:
        return failure('No player', 403)
    body = request.get_json(silent=True) or {}
    try:
        last = max(0, int(body.get('l', 0)))
    except (ValueError, TypeError):
        return failure('Invalid last message cursor', 400)
    if managed_match and cursor_relay.ENABLED:
        if last > 2**53 - 2:
            return failure('Invalid last message cursor', 400)
        result = cursor_relay.poll(
            session, (player_key(pid), pid + '-update', pid + '-sd', pid + '-seed'),
            player_key(opponent), last, sender_id=opponent, recipient_id=pid,
            content=g.pvzh_content_digest, idle_ttl=GAME_IDLE_TTL, join_ttl=JOIN_TTL,
            data_ttl=MATCH_TTL, wait_seconds=0.15 if getattr(g, "pvzh_hybrid_web", False) else 4,
        )
        code = result[0]
        if code == -1:
            return failure('Match ended while polling', 403)
        if code == -2:
            return failure('Cursor does not match current delivery', 409)
        observe_recorder(session)
        return {'m': [txt(result[1])] if code else [],
                'l': last + code, 'ty': 'PvpMessages'}
    if not managed_match:
        import anonymous_matchmaking as A
        if A.virtual(pid):return failure('Virtual identity is internal only',403)
    update = r.blpop([pid + '-update'], timeout=4)
    if managed_match:
        # Important: polling one player's game cannot extend an absent
        # opponent's Redis session forever (the v2 ghost-match bug).
        touch_caller(pid, session)
        observe_recorder(session)
    return {'m': [txt(update[1])] if update else [],
            'l': last + 1 if update else last,
            'ty': 'PvpMessages'}


@pvp.route('/history', methods=['GET'])
def history():
    return {'seasons': {}, 'version': None, 'id': get_id()}


@pvp.route('/playerPvpData', methods=['GET'])
def player_pvp_data():
    return {'gamesPlayed': 0, 'stars': 0, 'id': get_id(), 'version': None,
            'season': 'season_73', 'wins': 0, 'losses': 0, 'mmr': 1600,
            'rank': 50, 'streakBonus': 0, 'wonLastGame': False}


@pvp.route('/winGame/<ticket>', methods=['POST'])
def stock_win_game(ticket):
    if not cursor_relay.STOCK_WIN_REPORT:
        return failure('Stock win reporting is disabled', 404)
    pid, opponent, session, managed_match = pair()
    caller = state(pid)
    if not managed_match or not opponent or not cursor_relay.matches_stock_ticket(session, pid, ticket):
        return failure('Invalid current match ticket', 403)
    faction = caller.get('faction')
    if caller.get('session') != session or caller.get('status') != 'playing' or faction not in ('Plants', 'Zombies'):
        return failure('No active match for this ticket', 403)
    # The winner reports first on some clients. Do not remove the last queued
    # move or the opponent's session while that final move is still in flight.
    # A quiet peer can still lose normally during a long final combat.
    observe_recorder(session, faction)
    finish_balance(session, reason='client_win', winner=faction,
                   conceded_by=cursor_relay.accepted_concession(session) if cursor_relay.ENABLED else None)
    return {}


@pvp.route('/winGame', methods=['POST'])
@pvp.route('/gameComplete', methods=['POST'])
def complete_game():
    # The original prototype acknowledged completion without removing either
    # player's matched state. This stranded the pair in Redis indefinitely.
    pid = get_id()
    completed_session = None
    with r.lock(LOCK_NAME, timeout=5, blocking_timeout=2):
        st = state(pid)
        if (st and st.get('content') == g.pvzh_content_digest and
                st.get('status') in ('matched', 'playing')):
            if st.get('match_type')=='hybrid_test':
                import hybrid_local
                hs=hybrid_local.room(st.get('session'))
                if hs and hs['id']==st.get('session'):
                    hs['nativeCompleted']=True;hybrid_local.save(hs)
                    if hs.get('anonymous'):
                        try:
                            import spectator
                            spectator.retire('native-'+hs['id'],hs)
                        except Exception:
                            pass
            observe_recorder(st.get('session'),st.get('faction'))
            cleanup_session(pid)  # remove BOTH sides atomically
            completed_session = st.get('session')
    if completed_session:
        # Preserve the accepted stream for web to finish applying after native completion.
        import hybrid_local
        hs=hybrid_local.room(completed_session) if hybrid_local.enabled() else None
        if hs and hs['id']==completed_session and hs.get('recordBalance') and not hs.get('reportedWinner') and not cursor_relay.accepted_concession(completed_session):
            return {}
        finish_balance(completed_session, conceded_by=cursor_relay.accepted_concession(completed_session)
                       if cursor_relay.ENABLED else None)
    return {}


@pvp.route('/balance/completed', methods=['GET'])
def balance_download():
    return balance.download()


@pvp.route('/balance/completed/<match_id>/ack', methods=['POST'])
def balance_acknowledge(match_id):
    return balance.acknowledge(match_id)


@pvp.route('/balance/completed/manifest', methods=['GET'])
def balance_manifest():
    return balance.manifest()

@pvp.route('/balance/completed/<match_id>', methods=['GET'])
def balance_record(match_id):
    return balance.get_record(match_id)

@pvp.route('/balance/ack/batch', methods=['POST'])
def balance_ack_batch():
    return balance.acknowledge_batch()

@pvp.route('/balance/storage', methods=['GET'])
def balance_storage():
    return balance.storage()

@pvp.route('/balance/purge', methods=['POST'])
def balance_purge():
    return balance.purge()
