"""Deployment-owner credential; no public claim or secret-recovery endpoint."""
import hashlib, hmac, os, re
from flask import request

HEX = re.compile(r'[0-9a-f]{64}\Z')
SECRET = re.compile(r'[A-Za-z0-9_-]{43,128}\Z')

def hosted():
    return os.environ.get('PVZH_CLOUD_PRODUCTION') == '1'

def configured():
    return bool(HEX.fullmatch(os.environ.get('PVZH_OWNER_PASSWORD_SHA256', '')))

def valid(secret):
    if not configured() or not isinstance(secret,str) or not SECRET.fullmatch(secret):return False
    return hmac.compare_digest(hashlib.sha256(secret.encode('ascii')).hexdigest(),os.environ['PVZH_OWNER_PASSWORD_SHA256'])

def authorized():
    h=request.headers.get('Authorization','')
    return h.startswith('Bearer ') and valid(h[7:])

def ack_authorized():
    return valid(request.headers.get('X-PvZH-Owner-Password',''))
