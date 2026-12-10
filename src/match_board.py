"""Shared casual match parameters for native entity-model construction and web rooms."""
from copy import deepcopy

TERRAIN = ('Highground', 'Grass', 'Grass', 'Grass', 'Water')
TERRAIN_COMPONENT = {'Highground': '13', 'Grass': '12', 'Water': '4'}
BLOCK_TABLE = ((0, 10), (100, 20), (0, 30))
PLAYER = {'life': 20, 'maxHand': 10, 'resource': 1, 'hand': 4, 'powers': 1,
          'drawPerTurn': 1, 'meterMax': 80, 'startMeter': 0,
          'blockThreshold': 2147483647, 'canMulligan': True,
          'blockTable': [{'RngWeight': w, 'ChargeAmount': a} for w, a in BLOCK_TABLE]}


def web_board():
    return {'version': 1, 'layout': 'casual-v1', 'terrain': list(TERRAIN),
            'boards': {'Plants': 'Lawn_Plants', 'Zombies': 'Lawn_Zombies'},
            'playerOrder': 'Zombies', 'settings': {side: deepcopy(PLAYER) for side in ('Plants', 'Zombies')}}
