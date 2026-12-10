"""Shared casual match parameters for native entity-model construction and web rooms."""
from copy import deepcopy
import hashlib
import os

TERRAIN = ('Highground', 'Grass', 'Grass', 'Grass', 'Water')
TERRAIN_COMPONENT = {'Highground': '13', 'Grass': '12', 'Water': '4'}
BLOCK_TABLE = ((0, 10), (100, 20), (0, 30))
PLAYER = {'life': 20, 'maxHand': 10, 'resource': 1, 'hand': 4, 'powers': 1,
          'drawPerTurn': 1, 'meterMax': 80, 'startMeter': 0,
          'blockThreshold': 2147483647, 'canMulligan': True,
          'blockTable': [{'RngWeight': w, 'ChargeAmount': a} for w, a in BLOCK_TABLE]}


# Assets/Ship/Pvp/PvpBoards.asset, extracted from files/pvpdata_31.
# Native PvP scene pool, not the full installed scene catalog.
PVP_BOARDS = ('Arcade', 'Backyard', 'BrainFreeze', 'CaptCombustible', 'CastlePuttPutt', 'Citron', 'Disco', 'GrassKnuckles', 'Greenhouse', 'HauntedMansion', 'Impfinity', 'Junkyard', 'Lawn_Plants', 'Lawn_Zombies', 'Mine', 'Neptuna', 'NightCap', 'Professor', 'Rose', 'ShadowFalls', 'Stadium', 'ZMech', 'Zombopolis', 'ArenaInSpace', 'MeteorZ')
LEGACY_BOARDS = {'Plants': 'Lawn_Plants', 'Zombies': 'Lawn_Zombies'}


def pvp_scene(room_key):
    # Match room IDs are random. Derive a cosmetic selection independently of gameplay RNG.
    value = hashlib.sha256(('pvzh-pvp-scene-v1:' + str(room_key)).encode()).digest()
    return PVP_BOARDS[int.from_bytes(value, 'big') % len(PVP_BOARDS)]


def ruleset_board(board):
    """Keep visual-only variation out of historical Balance ruleset IDs."""
    scenes = board.get('boards', {})
    name = scenes.get('Plants')
    if name in PVP_BOARDS and scenes.get('Zombies') == name:
        return {**board, 'boards': dict(LEGACY_BOARDS)}
    return board


def web_board(room_key=None):
    boards = dict(LEGACY_BOARDS)
    if room_key is not None and os.environ.get('PVZH_RANDOM_PVP_BOARDS', '1') != '0':
        scene = pvp_scene(room_key)
        boards = {side: scene for side in boards}
    return {'version': 1, 'layout': 'casual-v1', 'terrain': list(TERRAIN),
            'boards': boards,
            'playerOrder': 'Zombies', 'settings': {side: deepcopy(PLAYER) for side in ('Plants', 'Zombies')}}
