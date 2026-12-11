"""Разбор текста кода скрипта на слова так же, как это делает движок.

Правила повторяют разбор движка (`TCodeAnalyzerEC`): строка открывается любой
кавычкой и закрывается тоже любой (`'` закрывается `"` и наоборот), обратная косая
черта внутри строки защищает следующий знак; комментарии `//` и `/* */` выбрасываются
уже после разбивки на слова. Отсюда особенность: кавычка внутри комментария открывает
строку, а строка «съедает» перевод строки, так что движок выкидывает вместе с
комментарием и следующий код — до строки с парной кавычкой.

Слово — всё, что не знак препинания и не пробел; если начинается с цифры, это число,
иначе имя. Как и движок, слово из шестнадцатеричных цифр с `h` на конце или из нулей
и единиц с `b` на конце считаем числом даже без ведущей цифры (`ffffh`, `101b`). Точка — отдельный знак, поэтому `1.5` даёт
число, точку и число.
"""

import re
from collections import namedtuple

Token = namedtuple("Token", "kind text line col end_line")
#: kind: name, num, str, op

#: слово, которое движок читает как число раньше, чем как имя: `ffffh`, `101b`
_LITERAL = re.compile(r"^(?:[0-9A-Fa-f]+[hH]|[01]+[bB])$")

_TWO = {"->", "&&", "||", "!=", "<<", ">>", "==", "<=", ">="}
_ONE = set("()[]{}.+-*/%&|^~!=<>;:,")


class Lexed(object):
    """Итог разбора: слова без комментариев и замечания о кавычках."""

    def __init__(self, tokens, eaten):
        self.tokens = tokens
        #: [(строка комментария, последняя съеденная строка)]
        self.eaten = eaten


def _raw_tokens(text):
    """Слова вместе с переводами строк и знаками комментариев."""
    out = []
    i = 0
    n = len(text)
    line = 1
    col = 0
    line_start = 0
    word_start = None

    def flush(end):
        if word_start is not None:
            word = text[word_start:end]
            kind = "num" if (word[0].isdigit() or _LITERAL.match(word)) else "name"
            out.append(Token(kind, word, word_line[0], word_start - word_line[1] + 1, word_line[0]))

    word_line = [1, 0]
    while i < n:
        c = text[i]
        if c in "\"'":
            flush(i)
            word_start = None
            start_line, start_col = line, i - line_start + 1
            j = i + 1
            buf = []
            while j < n:
                d = text[j]
                if d == "\\" and j + 1 < n:
                    buf.append(text[j:j + 2])
                    j += 2
                    continue
                if d in "\"'":
                    break
                if d == "\n":
                    line += 1
                    line_start = j + 1
                elif d == "\r":
                    if not (j + 1 < n and text[j + 1] == "\n"):
                        line += 1
                        line_start = j + 1
                buf.append(d)
                j += 1
            out.append(Token("str", "".join(buf), start_line, start_col, line))
            i = j + 1
            continue
        pair = text[i:i + 2]
        if pair in ("//", "/*", "*/"):
            flush(i)
            word_start = None
            out.append(Token("comment", pair, line, i - line_start + 1, line))
            i += 2
            continue
        if pair in _TWO:
            flush(i)
            word_start = None
            out.append(Token("op", pair, line, i - line_start + 1, line))
            i += 2
            continue
        if c in _ONE:
            flush(i)
            word_start = None
            out.append(Token("op", c, line, i - line_start + 1, line))
            i += 1
            continue
        if c in "\r\n":
            flush(i)
            word_start = None
            out.append(Token("nl", "\n", line, i - line_start + 1, line))
            if c == "\r" and i + 1 < n and text[i + 1] == "\n":
                i += 1
            line += 1
            line_start = i + 1
            i += 1
            continue
        if c in " \t" or c < " ":
            flush(i)
            word_start = None
            i += 1
            continue
        if word_start is None:
            word_start = i
            word_line[0] = line
            word_line[1] = line_start
        i += 1
    flush(n)
    return out


def _drop_comments(raw):
    """Выбросить комментарии так, как это делает движок."""
    out = []
    eaten = []
    line_comment = None
    depth = 0
    for token in raw:
        if line_comment is None and depth == 0:
            if token.kind == "comment" and token.text == "/*":
                depth = 1
                comment_line = token.line
            elif token.kind == "comment" and token.text == "//":
                line_comment = token.line
                comment_line = token.line
            elif token.kind != "nl":
                out.append(token)
            continue
        if token.kind == "str" and token.end_line > token.line:
            if eaten and eaten[-1][0] == comment_line:
                eaten[-1] = (comment_line, max(eaten[-1][1], token.end_line))
            else:
                eaten.append((comment_line, token.end_line))
        if depth and token.kind == "comment" and token.text == "/*":
            depth += 1
        elif line_comment is not None and token.kind == "nl":
            line_comment = None
        elif depth and token.kind == "comment" and token.text == "*/":
            depth -= 1
    return out, eaten


def lex(text):
    """Разобрать код на слова; вернуть `Lexed`."""
    tokens, eaten = _drop_comments(_raw_tokens(text))
    return Lexed(tokens, eaten)
