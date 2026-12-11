_TEXT_CHARS = set(map(ord, "–—‘’“”…№€"))


def misread_chars(text):
    """Сколько в тексте символов, которых в тексте скрипта не бывает. Так выглядит строка
    UTF-16, прочитанная со сдвигом на байт: «P» → U+5000, пробел → U+2000, кириллица →
    U+xx04. Блок с такими символами наш читатель `.scr` разобрал не с того места
    (ShuKlissan 06.10.2026: с седьмого состояния), и находки в нём — не ошибки мода."""
    count = 0
    for char in text or "":
        code = ord(char)
        if code < 0x100 or 0x400 <= code <= 0x4ff or code in _TEXT_CHARS:
            continue
        count += 1
    return count

