"""Обёртка ZL01/ZL02: подпись, длина распакованного, дальше поток zlib.

Так игра хранит сжатые куски — и в датниках, и в ресурсах. Длина записана
отдельно, чтобы распаковщик сразу знал, сколько выделять.
"""

import struct
import zlib

SIGNATURES = (b"ZL01", b"ZL02")
DEFAULT_SIGNATURE = b"ZL01"
HEADER_SIZE = 8

# Потоки игры начинаются с 78 DA — сжатие на максимальном уровне.
DEFAULT_LEVEL = 9
MAX_UNWRAP_SIZE = 256 * 1024 * 1024


class ZLError(ValueError):
    """Не обёртка ZL либо повреждённый поток."""


def looks_like(data):
    return len(data) >= HEADER_SIZE and data[:4] in SIGNATURES


def unwrap(data, max_size=MAX_UNWRAP_SIZE):
    """Распаковать обёртку. Возвращает (данные, подпись)."""
    if not looks_like(data):
        raise ZLError("нет подписи ZL01/ZL02")
    signature = data[:4]
    declared = struct.unpack_from("<I", data, 4)[0]
    if max_size is not None and declared > max_size:
        raise ZLError("объявленная длина %d превышает предел %d" % (declared, max_size))
    try:
        decompressor = zlib.decompressobj()
        body = decompressor.decompress(data[HEADER_SIZE:], declared + 1)
        if len(body) > declared or decompressor.unconsumed_tail:
            raise ZLError("распакованный поток превышает объявленную длину %d" % declared)
        tail = decompressor.flush(1)
        if tail:
            raise ZLError("распакованный поток превышает объявленную длину %d" % declared)
        if not decompressor.eof:
            raise ZLError("поток zlib оборван")
    except zlib.error as error:
        raise ZLError("поток zlib не распаковался: %s" % error)
    if len(body) != declared:
        raise ZLError("длина не сошлась: в заголовке %d, распаковалось %d" % (declared, len(body)))
    return body, signature


def wrap(data, signature=DEFAULT_SIGNATURE, level=DEFAULT_LEVEL, max_size=MAX_UNWRAP_SIZE):
    if signature not in SIGNATURES:
        raise ZLError("незнакомая подпись %r" % signature)
    if max_size is not None and len(data) > max_size:
        raise ZLError("размер данных %d превышает предел %d" % (len(data), max_size))
    return signature + struct.pack("<I", len(data)) + zlib.compress(data, level)
