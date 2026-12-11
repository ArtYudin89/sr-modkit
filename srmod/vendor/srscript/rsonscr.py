"""Исходник `.rson` и `.scr` рядом: собран ли этот `.scr` из этого исходника — без RScript.

Игра грузит `.scr`, автор правит `.rson`. Если после правки исходник не пересобрали (или рядом
лежит другой вариант исходника), находки по `.rson` к игре не относятся, а находки по `.scr` в
исходнике не найти. @Chenis_ka (`mods_audit`, 12.10.2026) сверяет пару сборкой RScript; здесь
пара сверяется своим кодом:

* пара — `.rson` и `.scr` в одной папке: имя `.scr` равно имени файла исходника или его
  `ScriptName` (без учёта регистра), как у `mods_audit`;
* исходник склеивается по правилам RScript (`rsongraph.py`, всегда — и исходник без схемы), `.scr`
  читается нашим декомпилятором (`source.load`);
* код обеих сторон режется на инструкции (по `;`, `{`, `}`), без пробелов и комментариев; строки
  в кавычках и `CT("Script.….N")` — одна заглушка: RScript уносит тексты в `Lang.dat` и ставит
  на их место `CT(…)`;
* сравниваются наборы инструкций всего скрипта, без порядка и без того, к какому состоянию
  они относятся: порядок узлов на одной высоте схемы и тип строк до состояний наш декомпилятор
  восстанавливает не всегда (`.local/experiments/2026-10-12/rscript-4.14f-corpus/README.md`).
  Перенос кода из состояния в состояние без других правок поэтому не виден.

Ошибки нашего читателя `.scr` расхождением не считаются. Инструкция исходника, которой нет в
разобранном `.scr`, но которая есть в его сырых строках UTF-16 (копий в байтах больше, чем в
разобранном), — потеря при чтении. Если такие потери есть (кроме однословных: `exit` бывает и
именем ответа) или в разобранном есть строки со сдвигом (`checks.misread_chars`), всё, что есть
только в `.scr`, не считается — расхождение тогда только то, чего в байтах `.scr` нет вовсе.
`.scr`, который декомпилятор не разобрал, не сверяется (`unknown`).

Сверено 12.10.2026: 113 исходников зеркала Universe, собранных RScript 4.14f, — расхождений нет
(у 4 отмечены потери нашего читателя, 2 `.scr` декомпилятор не разбирает); 11 пар модов Steam и
агрегатора, собранных RScript заново, — вердикт тот же, что у сборки (8 пар «другой версии»).
"""

import collections
import json
import os
import re

from . import lexer, source

RULE = "scr-not-from-rson"
KLASS = 19
#: сколько примеров с каждой стороны показывать в находке
EXAMPLES = 2


def statements(text):
    """[(инструкция, строка)]: слова через пробел, строки в кавычках и `CT("…")` — `#S`."""
    raw = lexer.lex(text).tokens
    tokens = []
    index = 0
    while index < len(raw):
        token = raw[index]
        if (token.kind == "name" and token.text == "CT" and index + 3 < len(raw)
                and raw[index + 1].text == "(" and raw[index + 2].kind == "str" and raw[index + 3].text == ")"):
            tokens.append(raw[index + 2])
            index += 4
            continue
        tokens.append(token)
        index += 1
    out = []
    words, line = [], None
    for token in tokens:
        if token.kind == "op" and token.text in (";", "{", "}"):
            if words:
                out.append((" ".join(words), line))
            words, line = [], None
            continue
        if line is None:
            line = token.line
        words.append("#S" if token.kind == "str" else token.text)
    if words:
        out.append((" ".join(words), line))
    return out


#: участок сырых байт `.scr`, похожий на текст кода (латиница, кириллица, знаки текста)
_TEXT_RUN = re.compile("[\t\n\r\x20-\x7eЀ-ӿ–—‘’“”…№]{2,}")


def raw_statements(data):
    """{инструкция: сколько раз} в сырых строках UTF-16 файла (при обоих выравниваниях: строки
    `.scr` не выровнены по двум байтам)."""
    found = collections.Counter()
    for shift in (0, 1):
        end = len(data) - ((len(data) - shift) % 2)
        text = data[shift:end].decode("utf-16-le", "replace")
        for run in _TEXT_RUN.findall(text):
            for item, _line in statements(run):
                found[item] += 1
    return found


def counted(units):
    """({инструкция: сколько раз}, {инструкция: (блок, строка) первого места})."""
    counter = collections.Counter()
    where = {}
    for unit in units:
        for text, line in statements(unit.text):
            counter[text] += 1
            where.setdefault(text, (unit, line))
    return counter, where


def sibling_scr(rson_path, script_name=None):
    """`.scr` того же скрипта в папке исходника: по имени файла, затем по `ScriptName`."""
    folder, base = os.path.split(os.path.abspath(rson_path))
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    scrs = dict((name.lower(), name) for name in names if name.lower().endswith(".scr"))
    for stem in (os.path.splitext(base)[0], script_name):
        if stem and (stem + ".scr").lower() in scrs:
            return os.path.join(folder, scrs[(stem + ".scr").lower()])
    return None


class Comparison(object):
    """Итог сверки пары: `status` — same, differs или unknown (сверить нельзя, `why`)."""

    def __init__(self, rson, scr):
        self.rson = rson
        self.scr = scr
        self.status = "unknown"
        self.why = ""
        self.statements = 0          # инструкций в склейке исходника
        self.only_rson = collections.Counter()
        self.only_scr = collections.Counter()
        self.lost = 0                # инструкций исходника, которые есть в байтах .scr, но не разобраны
        self.garbage = 0             # строк .scr, прочитанных со сдвигом
        self.rson_where = {}
        self.scr_where = {}
        self.units = []              # блоки склейки исходника

    @property
    def reader_trouble(self):
        return bool(self.lost or self.garbage)

    def as_dict(self):
        return {"rson": self.rson, "scr": self.scr, "status": self.status, "why": self.why,
                "statements": self.statements, "only_rson": sum(self.only_rson.values()),
                "only_scr": sum(self.only_scr.values()), "reader_lost": self.lost,
                "reader_misread": self.garbage}

    def examples(self):
        """([(код, где)] из исходника, [(код, где)] из .scr) — первые по месту."""
        def line_of(unit, line):
            index = line - 1
            return unit.lines[index].strip() if 0 <= index < len(unit.lines) else ""

        mine = []
        for text in sorted(self.only_rson, key=lambda t: _order(self.rson_where[t])):
            unit, line = self.rson_where[text]
            _number, shown, label = unit.place(line)
            mine.append((line_of(unit, line), "%s, стр. %d" % (label, shown)))
        theirs = []
        for text in sorted(self.only_scr, key=lambda t: _order(self.scr_where[t])):
            unit, line = self.scr_where[text]
            theirs.append((line_of(unit, line), unit.label))
        return mine[:EXAMPLES], theirs[:EXAMPLES]

    def message(self):
        mine, theirs = self.examples()
        parts = ["рядом лежит %s, но собран он не из этого исходника: из %d инструкций склейки в .scr "
                 "нет %d, а в .scr есть %d, которых нет в исходнике" % (
                     os.path.basename(self.scr), self.statements, sum(self.only_rson.values()),
                     sum(self.only_scr.values()))]
        if mine:
            parts.append("только в исходнике: %s" % "; ".join("«%s» (%s)" % (_short(code), where)
                                                             for code, where in mine))
        if theirs:
            parts.append("только в .scr: %s" % "; ".join("«%s» (%s)" % (_short(code), where)
                                                        for code, where in theirs))
        if self.reader_trouble:
            parts.append("часть .scr наш читатель разобрал неверно — сверено только то, чего в байтах "
                         ".scr нет вовсе")
        parts.append("игра грузит .scr, и находки по исходнику к ней могут не относиться — "
                     "пересоберите .scr из исходника или уберите устаревший файл")
        return "; ".join(parts)


def _order(place):
    unit, line = place
    number, shown, _label = unit.place(line)
    return (0, number, shown) if isinstance(number, int) else (1, str(number), shown)


def _short(code, limit=90):
    code = " ".join(code.split())
    return code if len(code) <= limit else code[:limit - 1] + "…"


def glued(script):
    """Блоки исходника склейкой RScript — и у исходника без схемы (`source.load` читает такой
    по узлам: для проверок разницы нет, а для сверки с `.scr` нужен вид RScript)."""
    return source._graph_units(script.vo, script.links)


def compare(rson_script, scr_path, scr_script=None):
    """Сверить исходник (`source.Script` из `.rson`) с `.scr` рядом (путь, разобранный — если уже есть)."""
    result = Comparison(rson_script.path, scr_path)
    try:
        units = result.units = glued(rson_script)
    except Exception as exc:  # noqa: BLE001 — схема автора может быть любой
        result.why = "исходник не склеивается: %s" % exc
        return result
    try:
        if scr_script is None:
            raise source.ScriptError("caller must supply a parsed SCR")
        with open(scr_path, "rb") as handle:
            data = handle.read()
    except (OSError, source.ScriptError) as exc:
        result.why = ".scr не разобран нашим читателем: %s" % exc
        return result
    mine, result.rson_where = counted(units)
    theirs, result.scr_where = counted(scr_script.units)
    result.statements = sum(mine.values())
    only_rson = mine - theirs
    only_scr = theirs - mine
    raw = raw_statements(data)
    lost = collections.Counter(dict((text, min(count, raw[text] - theirs[text]))
                                    for text, count in only_rson.items() if raw[text] > theirs[text]))
    from .checks import misread_chars
    garbage = collections.Counter(dict((text, count) for text, count in only_scr.items()
                                       if misread_chars(text)))
    result.lost = sum(lost.values())
    result.garbage = sum(garbage.values())
    result.only_rson = only_rson - lost
    # однословное (`exit`, имя) бывает в сырых строках и не кодом — имя ответа `DAnswer('exit')`
    trouble = any(" " in text for text in lost) or bool(garbage)
    result.only_scr = collections.Counter() if trouble else only_scr - garbage
    if not trouble:
        result.lost = sum(count for text, count in lost.items() if " " in text)
    result.status = "differs" if result.only_rson or result.only_scr else "same"
    return result


def first_place(comparison, units):
    """(блок склейки, строка) для находки: первое место «только в исходнике», иначе первая
    строка склейки того же владельца, что у первого места «только в .scr», иначе начало склейки."""
    if comparison.only_rson:
        text = sorted(comparison.only_rson, key=lambda t: _order(comparison.rson_where[t]))[0]
        return comparison.rson_where[text]
    if comparison.only_scr:
        text = sorted(comparison.only_scr, key=lambda t: _order(comparison.scr_where[t]))[0]
        owner = comparison.scr_where[text][0].owner
        for unit in units:
            if unit.owner == owner and unit.lines:
                return unit, 1
    for unit in units:
        if unit.lines:
            return unit, 1
    return None, 0

