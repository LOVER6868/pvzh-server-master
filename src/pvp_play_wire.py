"""Recognize the Android Casual concession observed on the PvP wire."""
import base64


def _varint(data, offset):
    value = 0
    for shift in range(0, 70, 7):
        if offset >= len(data):
            break
        byte = data[offset]
        offset += 1
        if shift == 63 and byte > 1:
            break
        value |= (byte & 127) << shift
        if byte < 128:
            return value, offset
    raise ValueError('Malformed varint')


def conceding_faction(encoded_play):
    # GameCommandDto.Play is field 1; its PlayType is scalar field 5.
    # The native enum and an Android concession capture both identify type 8.
    if not isinstance(encoded_play, str) or not 0 < len(encoded_play) <= 256:
        return None
    try:
        data = base64.b64decode(encoded_play, validate=True)
        tag, offset = _varint(data, 0)
        if tag != 10:
            return None
        size, offset = _varint(data, offset)
        if size != len(data) - offset:
            return None
        fields = {}
        while offset < len(data):
            tag, offset = _varint(data, offset)
            field = tag >> 3
            if tag & 7 or field not in (1, 2, 3, 4, 5) or field in fields:
                return None
            fields[field], offset = _varint(data, offset)
        if (set(fields) == {1, 2, 3, 4, 5} and fields[2] == fields[3]
                and fields[4] == 0 and fields[5] == 8):
            return {0: 'Zombies', 5: 'Plants'}.get(fields[2])
        return None
    except ValueError:
        return None
