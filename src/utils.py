import base64
import os
import time
from collections import OrderedDict

from match_board import PLAYER, TERRAIN, TERRAIN_COMPONENT, BLOCK_TABLE

import blackboxprotobuf
from flask import request
from redis import BlockingConnectionPool, Redis

redis_url = os.environ['REDIS_URL']
redis_options = {}
if os.environ.get('PVZH_CLOUD_PRODUCTION') == '1':
    redis_options = {'socket_connect_timeout': 3, 'socket_timeout': 5, 'health_check_interval': 30}
redis_limit = os.environ.get('PVZH_REDIS_MAX_CONNECTIONS')
if redis_limit is None:
    r = Redis.from_url(redis_url, **redis_options)
else:
    max_connections = int(redis_limit)
    if max_connections < 1:
        raise ValueError('PVZH_REDIS_MAX_CONNECTIONS must be positive')
    r = Redis(connection_pool=BlockingConnectionPool.from_url(
        redis_url, max_connections=max_connections, timeout=2, **redis_options,
    ))

def root():
    return request.root_url[:-1].replace('http:', 'https:')

def get_id():
    return request.headers.get("eadp-persona-id")


def it_should_be_there_soon(key):
    for _ in range(20):
        sd = r.get(key)
        if sd is not None:
            return sd
        time.sleep(0.25)
    return b''


entity_model_typedef = OrderedDict({
    '1': OrderedDict({
        'name': '',
        'type': 'message',
        'field_order': ['1', '1',
                        '1', '1',
                        '1', '1',
                        '1', '1',
                        '1', '1',
                        '1', '1',
                        '1', '1',
                        '1',
                        '2'],
        'seen_repeated': True,
        'message_typedef': OrderedDict(
            {
                '1': OrderedDict({
                    'name': '',
                    'type': 'message',
                    'field_order': [
                        '3'],
                    'seen_repeated': True,
                    'message_typedef': OrderedDict(
                        {
                            '1': OrderedDict({
                                'name': '',
                                'type': 'message',
                                'field_order': [
                                    '4'],
                                'message_typedef': OrderedDict({
                                    '4': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'message',
                                            'field_order': [],
                                            'message_typedef': OrderedDict()
                                        }),
                                    '12': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'message',
                                            'field_order': [],
                                            'message_typedef': OrderedDict()
                                        }),
                                    '13': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'message',
                                            'field_order': [],
                                            'message_typedef': OrderedDict()
                                        }),
                                    '16': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'message',
                                            'field_order': [],
                                            'message_typedef': OrderedDict()
                                        }),
                                    '28': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'message',
                                            'field_order': [],
                                            'message_typedef': OrderedDict()
                                        }),
                                    '35': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'message',
                                            'field_order': [],
                                            'message_typedef': OrderedDict()
                                        }),
                                    '66': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'message',
                                            'field_order': [],
                                            'message_typedef': OrderedDict()
                                        }),
                                    '69': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'message',
                                            'field_order': [],
                                            'message_typedef': OrderedDict()
                                        })
                                })
                            }),
                            '3': OrderedDict({
                                'name': '',
                                'type': 'message',
                                'field_order': [
                                    '2', '3'],
                                'message_typedef': OrderedDict({
                                    '2': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'int'
                                        }),
                                    '3': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'int'
                                        })
                                })
                            }),
                            '10': OrderedDict({
                                'name': '',
                                'type': 'message',
                                'field_order': [
                                    '1', '2'],
                                'message_typedef': OrderedDict({
                                    '1': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'int'
                                        }),
                                    '2': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'int'
                                        })
                                })
                            }),
                            '11': OrderedDict(
                                {
                                    'name': '',
                                    'type': 'message',
                                    'field_order': [
                                        '1'],
                                    'message_typedef': OrderedDict(
                                        {
                                            '1': OrderedDict({
                                                'name': '',
                                                'type': 'int'
                                            })
                                        })
                                }),
                            '13': OrderedDict(
                                {
                                    'name': '',
                                    'type': 'message',
                                    'field_order': [],
                                    'message_typedef': OrderedDict()
                                }),
                            '14': OrderedDict(
                                {
                                    'name': '',
                                    'type': 'message',
                                    'field_order': [
                                        '1'],
                                    'message_typedef': OrderedDict(
                                        {
                                            '1': OrderedDict({
                                                'name': '',
                                                'type': 'int'
                                            })
                                        })
                                }),
                            '16': OrderedDict({
                                'name': '',
                                'type': 'message',
                                'field_order': [
                                    '1', '2', '3'],
                                'message_typedef': OrderedDict({
                                    '1': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'int'
                                        }),
                                    '2': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'int'
                                        }),
                                    '3': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'int'
                                        })
                                })
                            }),
                            '20': OrderedDict({
                                'name': '',
                                'type': 'message',
                                'field_order': [
                                    '1'],
                                'message_typedef': OrderedDict(
                                    {
                                        '1': OrderedDict({
                                            'name': '',
                                            'type': 'int'
                                        })
                                    })
                            }),
                            '21': OrderedDict(
                                {
                                    'name': '',
                                    'type': 'message',
                                    'field_order': [
                                        '1'],
                                    'message_typedef': OrderedDict(
                                        {
                                            '1': OrderedDict({
                                                'name': '',
                                                'type': 'int'
                                            })
                                        })
                                }),
                            '24': OrderedDict({
                                'name': '',
                                'type': 'message',
                                'field_order': [
                                    '1', '2'],
                                'message_typedef': OrderedDict({
                                    '1': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'string'
                                        }),
                                    '2': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'string'
                                        })
                                })
                            }),
                            '26': OrderedDict(
                                {
                                    'name': '',
                                    'type': 'message',
                                    'field_order': [],
                                    'message_typedef': OrderedDict()
                                }),
                            '28': OrderedDict({
                                'name': '',
                                'type': 'message',
                                'field_order': [
                                    '1', '1', '1',
                                    '1'],
                                'message_typedef': OrderedDict({
                                    '1': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'message',
                                            'field_order': [
                                                '1',
                                                '2'],
                                            'seen_repeated': True,
                                            'message_typedef': OrderedDict(
                                                {
                                                    '1': OrderedDict(
                                                        {
                                                            'name': '',
                                                            'type': 'int'
                                                        }),
                                                    '2': OrderedDict(
                                                        {
                                                            'name': '',
                                                            'type': 'int'
                                                        })
                                                })
                                        })
                                })
                            }),
                            '29': OrderedDict({
                                'name': '',
                                'type': 'message',
                                'field_order': [
                                    '1'],
                                'message_typedef': OrderedDict(
                                    {
                                        '1': OrderedDict({
                                            'name': '',
                                            'type': 'int'
                                        })
                                    })
                            }),
                            '32': OrderedDict(
                                {
                                    'name': '',
                                    'type': 'message',
                                    'field_order': ['1',
                                                    '2'],
                                    'message_typedef': OrderedDict(
                                        {
                                            '1': OrderedDict({
                                                'name': '',
                                                'type': 'message',
                                                'field_order': [
                                                    '1'],
                                                'message_typedef': OrderedDict({
                                                    '1': OrderedDict(
                                                        {
                                                            'name': '',
                                                            'type': 'int'
                                                        })
                                                })
                                            }),
                                            '2': OrderedDict(
                                                {
                                                    'name': '',
                                                    'type': 'int'
                                                })
                                        })
                                }),
                            '33': OrderedDict({
                                'name': '',
                                'type': 'message',
                                'field_order': [
                                    '1', '2', '3',
                                    '4'],
                                'message_typedef': OrderedDict({
                                    '1': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'message',
                                            'field_order': [
                                                '1',
                                                '1',
                                                '1'],
                                            'message_typedef': OrderedDict(
                                                {
                                                    '1': OrderedDict(
                                                        {
                                                            'name': '',
                                                            'type': 'message',
                                                            'field_order': [
                                                                '1',
                                                                '2'],
                                                            'seen_repeated': True,
                                                            'message_typedef': OrderedDict(
                                                                {
                                                                    '1': OrderedDict(
                                                                        {
                                                                            'name': '',
                                                                            'type': 'int'
                                                                        }),
                                                                    '2': OrderedDict(
                                                                        {
                                                                            'name': '',
                                                                            'type': 'int'
                                                                        })
                                                                })
                                                        })
                                                })
                                        }),
                                    '2': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'int'
                                        }),
                                    '3': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'int'
                                        }),
                                    '4': OrderedDict(
                                        {
                                            'name': '',
                                            'type': 'int'
                                        })
                                })
                            }),
                            '34': OrderedDict({
                                'name': '',
                                'type': 'message',
                                'field_order': [
                                    '1'],
                                'message_typedef': OrderedDict(
                                    {
                                        '1': OrderedDict({
                                            'name': '',
                                            'type': 'int'
                                        })
                                    })
                            }),
                            '35': OrderedDict(
                                {
                                    'name': '',
                                    'type': 'message',
                                    'field_order': [
                                        '1'],
                                    'message_typedef': OrderedDict(
                                        {
                                            '1': OrderedDict({
                                                'name': '',
                                                'type': 'int'
                                            })
                                        })
                                }),
                            '37': OrderedDict({
                                'name': '',
                                'type': 'message',
                                'field_order': [
                                    '1'],
                                'message_typedef': OrderedDict(
                                    {
                                        '1': OrderedDict({
                                            'name': '',
                                            'type': 'int'
                                        })
                                    })
                            }),
                            '54': OrderedDict({
                                'name': '',
                                'type': 'message',
                                'field_order': [
                                    '1'],
                                'message_typedef': OrderedDict(
                                    {
                                        '1': OrderedDict({
                                            'name': '',
                                            'type': 'string'
                                        })
                                    })
                            }),
                            '55': OrderedDict(
                                {
                                    'name': '',
                                    'type': 'message',
                                    'field_order': [],
                                    'message_typedef': OrderedDict()
                                }),
                            '68': OrderedDict(
                                {
                                    'name': '',
                                    'type': 'message',
                                    'field_order': [
                                        '2'],
                                    'message_typedef': OrderedDict({
                                        '2': OrderedDict(
                                            {
                                                'name': '',
                                                'type': 'message',
                                                'field_order': [
                                                    '1',
                                                    '2'],
                                                'message_typedef': OrderedDict(
                                                    {
                                                        '1': OrderedDict(
                                                            {
                                                                'name': '',
                                                                'type': 'message',
                                                                'field_order': [
                                                                    '1'],
                                                                'message_typedef': OrderedDict(
                                                                    {
                                                                        '1': OrderedDict(
                                                                            {
                                                                                'name': '',
                                                                                'type': 'int'
                                                                            })
                                                                    })
                                                            }),
                                                        '2': OrderedDict(
                                                            {
                                                                'name': '',
                                                                'type': 'int'
                                                            })
                                                    })
                                            })
                                    })
                                })
                        })
                }),
                '2': OrderedDict({
                    'name': '',
                    'type': 'int'
                })
            })
    }),
    '2': OrderedDict({
        'name': '',
        'type': 'int'
    })
})
rng_typedef = OrderedDict({
    '1': OrderedDict({
        'name': '',
        'type': 'int'
    }),
    '2': OrderedDict({
        'name': '',
        'type': 'int'
    })
})
mask = ~(-1 << 60)


def ordered_selection_pool(selection, pool):
    counts = selection['Deck'][pool]
    return [int(guid) for guid, count in counts.items() for _ in range(count)]


def make_entity_model(sd1, sd2, *, board=None):
    if sd1["Faction"] == "Zombies":
        zombie_sd = sd1
        plant_sd = sd2
    else:
        plant_sd = sd1
        zombie_sd = sd2

    print(
        "[PVP ENTITY zombie]",
        "PlayerId=", zombie_sd.get("PlayerId"),
        "Faction=", zombie_sd.get("Faction"),
        "HeroId=", repr(zombie_sd.get("HeroId")),
        "HeroAssetId=", repr(zombie_sd.get("HeroAssetId")),
        "HeroAssetIdType=", type(zombie_sd.get("HeroAssetId")).__name__,
        "super=", (zombie_sd.get("Deck") or {}).get("super"),
        flush=True
    )
    print(
        "[PVP ENTITY plant]",
        "PlayerId=", plant_sd.get("PlayerId"),
        "Faction=", plant_sd.get("Faction"),
        "HeroId=", repr(plant_sd.get("HeroId")),
        "HeroAssetId=", repr(plant_sd.get("HeroAssetId")),
        "HeroAssetIdType=", type(plant_sd.get("HeroAssetId")).__name__,
        "super=", (plant_sd.get("Deck") or {}).get("super"),
        flush=True
    )

    for side, selection_data in (("zombie", zombie_sd), ("plant", plant_sd)):
        hero_asset_id = selection_data.get("HeroAssetId")
        if not isinstance(hero_asset_id, str) or not hero_asset_id:
            raise ValueError(
                "PVP entity model cannot encode component 24 field 2: "
                f"{side} HeroAssetId must be a non-empty string, got {hero_asset_id!r}; "
                f"PlayerId={selection_data.get('PlayerId')!r}, "
                f"HeroId={selection_data.get('HeroId')!r}"
            )

    zombie_id = zombie_sd["PlayerId"]
    zombie_hero = {
        "1": zombie_sd['HeroId'],
        "2": zombie_sd['HeroAssetId']
    }
    zombie_main_deck = [{"1": -1, "2": guid} for guid in ordered_selection_pool(zombie_sd, "main")]
    zombie_super_deck = [{"1": -1, "2": guid} for guid in ordered_selection_pool(zombie_sd, "super")]
    plant_id = plant_sd["PlayerId"]
    plant_hero = {
        "1": plant_sd['HeroId'],
        "2": plant_sd['HeroAssetId']
    }
    plant_main_deck = [{"1": -1, "2": guid} for guid in ordered_selection_pool(plant_sd, "main")]
    plant_super_deck = [{"1": -1, "2": guid} for guid in ordered_selection_pool(plant_sd, "super")]
    zcfg = board["settings"]["Zombies"] if board else PLAYER
    pcfg = board["settings"]["Plants"] if board else PLAYER
    model_json = {
        "1": [
            {
                "1": [
                    {
                        "54": {
                            "1": zombie_id
                        }
                    }, {
                        "68": {
                            "2": {
                                "1": {
                                    "1": zcfg["life"]  # initial health?
                                },
                                "2": 0
                            }
                        }
                    }, {
                        "37": {
                            "1": 0
                        }
                    },
                    {
                        "1": {
                            "28": {}
                        }
                    }, {
                        "11": {
                            "1": 1
                        }
                    }, {
                        "35": {
                            "1": 2
                        }
                    }, {
                        "21": {
                            "1": 3
                        }
                    }, {
                        "14": {
                            "1": 4
                        }
                    },
                    {
                        "32": {
                            "1": {
                                "1": zcfg["resource"]
                            },
                            "2": 0
                        }
                    }, {
                        "33": {  # block meter chances
                            "1": {
                                "1": [{"1": w, "2": a} for w, a in BLOCK_TABLE]
                            },
                            "2": PLAYER["blockThreshold"],  # SuperBlockHealthThreshold?
                            "3": zcfg["startMeter"],
                            "4": PLAYER["meterMax"]  # block meter max
                        }
                    }, {
                        "55": {}
                    }, {
                        "1": {
                            "35": {}
                        }
                    }, {
                        "1": {
                            "66": {}
                        }
                    }, {
                        "1": {
                            "69": {}
                        }
                    },
                    {
                        "24": zombie_hero
                    }],
                "2": 0
            },
            {
                "1": [{
                    "10": {
                        "1": 0,
                        "2": 1
                    }
                }, {
                    "28": {
                        "1": zombie_main_deck
                    }
                }],
                "2": 1
            },
            {
                "1": [{
                    "34": {
                        "1": 1
                    }
                }, {
                    "28": {
                        "1": zombie_super_deck
                    }
                }],
                "2": 2
            }, {
                "1": [{
                    "20": {
                        "1": zcfg["maxHand"]  # max hand size?
                    }
                }, {
                    "37": {
                        "1": 0
                    }
                }, {
                    "16": {
                        "1": zcfg["hand"],  # initial cards?
                        "2": zcfg["powers"],  # initial superpowers?
                        "3": zcfg["drawPerTurn"]  # cards per turn?
                    }
                }, {
                    "29": {
                        "1": 0
                    }
                },
                    {
                        "11": {
                            "1": 1
                        }
                    }, {
                        "35": {
                            "1": 2
                        }
                    }],
                "2": 3
            }, {
                "1": [{
                    "13": {}
                }],
                "2": 4
            }, {
                "1": [{
                    "54": {
                        "1": plant_id
                    }
                }, {
                    "68": {
                        "2": {
                            "1": {
                                "1": pcfg["life"]
                            },
                            "2": 0
                        }
                    }
                }, {
                    "37": {
                        "1": 0
                    }
                },
                    {
                        "1": {
                            "16": {}
                        }
                    }, {
                        "11": {
                            "1": 6
                        }
                    }, {
                        "35": {
                            "1": 7
                        }
                    }, {
                        "21": {
                            "1": 8
                        }
                    }, {
                        "14": {
                            "1": 9
                        }
                    },
                    {
                        "32": {
                            "1": {
                                "1": pcfg["resource"]
                            },
                            "2": 0
                        }
                    }, {
                        "33": {
                            "1": {
                                "1": [{"1": w, "2": a} for w, a in BLOCK_TABLE]
                            },
                            "2": PLAYER["blockThreshold"],
                            "3": pcfg["startMeter"],
                            "4": PLAYER["meterMax"]
                        }
                    }, {
                        "55": {}
                    }, {
                        "1": {
                            "35": {}
                        }
                    }, {
                        "1": {
                            "66": {}
                        }
                    }, {
                        "1": {
                            "69": {}
                        }
                    },
                    {
                        "24": plant_hero
                    }],
                "2": 5
            },
            {
                "1": [{
                    "10": {
                        "1": 0,
                        "2": 1
                    }
                }, {
                    "28": {
                        "1": plant_main_deck
                    }
                }],
                "2": 6
            },
            {
                "1": [{
                    "34": {
                        "1": 1
                    }
                }, {
                    "28": {
                        "1": plant_super_deck
                    }
                }],
                "2": 7
            },
            {
                "1": [{
                    "20": {
                        "1": pcfg["maxHand"]
                    }
                }, {
                    "37": {
                        "1": 0
                    }
                }, {
                    "16": {
                        "1": pcfg["hand"],
                        "2": pcfg["powers"],
                        "3": pcfg["drawPerTurn"]
                    }
                }, {
                    "29": {
                        "1": 5
                    }
                },
                    {
                        "11": {
                            "1": 6
                        }
                    }, {
                        "35": {
                            "1": 7
                        }
                    }],
                "2": 8
            }, {
                "1": [{
                    "13": {}
                }],
                "2": 9
            }, {
                "1": [{
                    "26": {}
                }],
                "2": 10
            },

            *[{"1": [{"3": {"2": i, "3": -1}}, {"1": {TERRAIN_COMPONENT[terrain]: {}}}], "2": 11 + i}
              for i, terrain in enumerate(board["terrain"] if board else TERRAIN)]],
        "2": 16
    }
    return base64.b64encode(blackboxprotobuf.encode_message(model_json, entity_model_typedef)).decode()


def make_rng(rng_seed):
    return base64.b64encode(blackboxprotobuf.encode_message({
        '1': rng_seed & mask,
        '2': 0
    }, rng_typedef)).decode()
