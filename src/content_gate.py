"""Content compatibility gate for PvZ Heroes Casual matchmaking.

Compares the SHA-256 digest of the entire decompressed UnityFS serialized
card_data stream (NOT the outer file bytes or a manually provided version).
Fail closed if missing, unknown, or malformed. This is a desync filter, not
cryptographic proof of a trustworthy client (client headers can be spoofed).
"""
import hmac
import json
import os
import re
from pathlib import Path

from flask import request, g

HEADER = 'X-PvZH-Content-SHA256'
ALGORITHM = 'unityfs-uncompressed-stream-sha256-v1'
CONFIG_PATH = Path(__file__).with_name('card_content_gate.json')
HEX256 = re.compile(r'[a-f0-9]{64}\Z')


def load_policy():
    with CONFIG_PATH.open(encoding='utf-8') as f:
        policy = json.load(f)
    configured = os.environ.get('PVZH_CARD_CONTENT_GATE_ENABLED')
    if configured is not None and configured not in ('0', '1'):
        raise RuntimeError('PVZH_CARD_CONTENT_GATE_ENABLED must be 0 or 1')
    enabled = policy.get('enabled', True) if configured is None else configured == '1'
    if type(enabled) is not bool:
        raise RuntimeError('card_content_gate.json: enabled must be true or false')
    if not enabled:
        return False, ()
    if policy.get('algorithm') != ALGORITHM:
        raise RuntimeError('Unsupported card content fingerprint algorithm')
    digests = policy.get('allowed_digests')
    if not isinstance(digests, list) or not digests or any(
        not isinstance(x, str) or not HEX256.fullmatch(x) for x in digests
    ):
        raise RuntimeError('card_content_gate.json needs valid digest(s)')
    return True, tuple(digests)


# Load once at worker startup (update policy => restart server).
ENABLED, ALLOWED = load_policy()
# Optional per-fingerprint engine mode. Do not assume one digest can safely run both rulesets.
with CONFIG_PATH.open(encoding='utf-8') as f:
    HYBRID_RULESETS = json.load(f).get('hybrid_rulesets', {})
if not isinstance(HYBRID_RULESETS,dict) or any(
    not isinstance(k,str) or not HEX256.fullmatch(k) or v not in ('stock','custom')
    for k,v in HYBRID_RULESETS.items()
):
    raise RuntimeError('card_content_gate.json: hybrid_rulesets must map digests to stock or custom')
if ENABLED and os.environ.get('PVZH_CLOUD_PRODUCTION')=='1' and sum(2 if HYBRID_RULESETS.get(d,'custom')=='custom' else 1 for d in set(ALLOWED))>128:
    raise RuntimeError('Hosted fingerprint policy exceeds 128 generated version profiles')
UNVERIFIED_CARD_DATA = os.environ.get('PVZH_UNVERIFIED_CARD_DATA', '')
if UNVERIFIED_CARD_DATA and (not ENABLED or UNVERIFIED_CARD_DATA not in ALLOWED):
    raise RuntimeError('Unverified pool requires an enabled content gate and an allowlisted card-data fingerprint')


def verify_content_header():
    import hybrid_local
    if hybrid_local.enabled():
        digest=hybrid_local.content_digest()
        if digest:
            g.pvzh_content_digest=digest
            return None
    from version_routes import selected
    route=selected()
    if route:
        if ENABLED:
            reported = request.headers.get(HEADER, '')
            if not HEX256.fullmatch(reported):
                return {'ty': 'MatchFailed', 'error': 'CardDataNotInstalled'}, 403
            if route['identityKind'] != 'native' or not hmac.compare_digest(reported, route['digest']):
                return {'ty': 'MatchFailed', 'error': 'CardDataMismatch'}, 409
        g.pvzh_content_digest = "hybrid-profile:"+route["profileId"]
        return None
    if not ENABLED:
        # Use one shared queue and session key for all clients while disabled.
        g.pvzh_content_digest = 'card-data-gate-disabled'
        return None
    reported = request.headers.get(HEADER, '')
    if not reported and UNVERIFIED_CARD_DATA:
        g.pvzh_content_digest = 'unverified:' + UNVERIFIED_CARD_DATA
        return None
    if not HEX256.fullmatch(reported):
        return {'ty': 'MatchFailed', 'error': 'CardDataNotInstalled'}, 403
    if not any(hmac.compare_digest(reported, valid) for valid in ALLOWED):
        return {'ty': 'MatchFailed', 'error': 'CardDataMismatch'}, 409
    g.pvzh_content_digest = reported
    return None

