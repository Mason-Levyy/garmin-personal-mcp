"""Builds small synthetic FIT files, so tests need no captured activity."""

import io
import struct
import zipfile

ENUM = (1, 0x00, "B")
UINT8 = (1, 0x02, "B")
UINT16 = (2, 0x84, "H")
UINT32 = (4, 0x86, "I")

LAP = 19
SESSION = 18
SESSION_LAYOUT = ((2, UINT32), (7, UINT32), (5, ENUM), (6, ENUM))
RECORD = 20
RECORD_LAYOUT = ((253, UINT32), (3, UINT8))

LAP_LAYOUT = (
    (254, UINT16),
    (253, UINT32),
    (2, UINT32),
    (7, UINT32),
    (8, UINT32),
    (9, UINT32),
    (13, UINT16),
    (110, UINT32),
    (15, UINT8),
    (16, UINT8),
    (17, UINT8),
    (120, UINT16),
    (23, ENUM),
    (24, ENUM),
    (25, ENUM),
    (39, ENUM),
    (32, UINT16),
    (40, UINT16),
    (38, ENUM),
    (33, UINT16),
)


def definition(local_type, global_number, layout, *, byte_order="<", developer=()):
    header = 0x40 | local_type
    if developer:
        header |= 0x20
    architecture = 0
    if byte_order == ">":
        architecture = 1
    body = struct.pack(byte_order + "BBHB", 0, architecture, global_number, len(layout))
    for number, (size, base_type, _) in layout:
        body += bytes([number, size, base_type])
    if developer:
        body += bytes([len(developer)])
        for index, size in enumerate(developer):
            body += bytes([index, size, 0])
    return bytes([header]) + body


def message(
    local_type, layout, values, *, byte_order="<", developer=b"", compressed=False
):
    header = local_type
    if compressed:
        header = 0x80 | (local_type << 5)
    body = b"".join(
        struct.pack(byte_order + code, values[number])
        for number, (_, _, code) in layout
    )
    return bytes([header]) + body + developer


def fit_file(*records):
    payload = b"".join(records)
    header = struct.pack("<BBHI4sH", 14, 0x20, 2100, len(payload), b".FIT", 0)
    return header + payload + b"\0\0"


def lap_values(overrides=None):
    values = {
        254: 0,
        253: 1100000000,
        2: 1100000000,
        7: 290000,
        8: 280500,
        9: 100000,
        13: 3565,
        110: 3565,
        15: 155,
        16: 166,
        17: 85,
        120: 11800,
        23: 0,
        24: 2,
        25: 1,
        39: 0,
        32: 0xFFFF,
        40: 0xFFFF,
        38: 0xFF,
        33: 0xFFFF,
    }
    values.update(overrides or {})
    return values


def recorded(values, layout=LAP_LAYOUT):
    invalid = {"B": 0xFF, "H": 0xFFFF, "I": 0xFFFFFFFF}
    return {
        number: values[number]
        for number, (_, _, code) in layout
        if values[number] != invalid[code]
    }


def zipped(name, content):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(name, content)
    return buffer.getvalue()
