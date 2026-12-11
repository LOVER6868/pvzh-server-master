"""Issue isolated Bloom guest identities from a 256-bit installation credential."""
import hashlib
import re

from flask import Blueprint, Response, request

bp = Blueprint("guest_identity", __name__)
INSTALLATION_KEY = re.compile(r"[0-9a-f]{64}")


@bp.post("/bloom/guest/v1/identity")
def issue_guest():
    key = request.headers.get("X-Bloom-Installation-Key", "")
    if not INSTALLATION_KEY.fullmatch(key):
        return {"error": "Invalid installation credential"}, 400

    credential = bytes.fromhex(key)
    identity = hashlib.sha256(b"bloom-guest-id-v1\0" + credential).digest()
    player = 8_000_000_000_000_000 + int.from_bytes(identity[:8], "big") % 1_000_000_000_000_000
    token = hashlib.sha256(b"bloom-guest-token-v1\0" + credential).hexdigest()
    response = Response(f"{player}\n{token}\n", mimetype="text/plain")
    response.headers["Cache-Control"] = "no-store"
    return response
