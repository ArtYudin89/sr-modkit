"""Скрипт мода как набор блоков кода: из `.scr` через rson-decompiler или из `.rson`.

Блок — кусок кода, который движок разбирает отдельно: код запуска (`Global`),
код инициализации (`Init`), код хода, код состояния, диалога, реплики, ответа и
код событий состояния (`OnActCode`). Для каждого блока известны номер объекта в RSON
(`#`), его тип и к чему он привязан связями графа.

Исходник RScript со схемой (условия, цепочки узлов, стрелки в состояния и реплики) движок
никогда не видит: RScript склеивает узлы в строки `.scr` (`rsongraph.py`). Такой `.rson`
читается склейкой — блок равен будущей строке `.scr`, а у каждой строки известен узел схемы.
До 12.10.2026 каждый узел был отдельным блоком, и объявление из соседнего узла той же склейки
считалось невидимым (ложные `undeclared-name` на исходниках — замечание @Chenis_ka).
"""


from . import rsongraph

#: разделы RSON, имена объектов которых движок видит как переменные скрипта
#: (они лежат в таблице переменных `.scr`); имён состояний там нет
OBJECT_SECTIONS = ("Stars", "Planets", "Ships", "Items", "Groups", "Dialogs", "Places")


class ScriptError(Exception):
    """Файл не удалось разобрать."""


class Unit(object):
    """Один блок кода."""

    __slots__ = ("kind", "code_type", "number", "owner", "lines", "first_line", "label", "refs", "partner",
                 "origins")

    def __init__(self, kind, code_type, number, owner, lines, first_line=1, refs=(), origins=None):
        self.kind = kind            # global, init, code, act
        self.code_type = code_type  # как в RSON: Global, Init, Turn, DialogBegin, OnActCode
        self.number = number        # поле "#" объекта RSON
        self.owner = owner          # к чему привязан (строка) или ""
        self.lines = lines          # строки кода
        self.first_line = first_line
        self.refs = list(refs)      # [(раздел RSON, объект)] — к чему привязан связями
        # блок, чьи объявления движок видит в этом же блоке (вызов DText/DAnswer — код его реплики)
        self.partner = None
        # склейка RScript (`rsongraph`): для каждой строки — (номер узла, строка узла) или None
        self.origins = origins
        if origins is not None:
            where = "склейка RScript"
        else:
            where = "блок #%s" % number if number is not None else "блок"
        text = "%s (%s" % (where, code_type)
        if owner:
            text += ", " + owner
        self.label = text + ")"

    @property
    def text(self):
        return "\n".join(self.lines)

    def place(self, line):
        """(номер, строка, где) для показа строки `line` блока. У склейки RScript — узел схемы,
        из которого строка пришла, и строка в нём: «узел #137 (Turn, состояние X)»."""
        origin = self.origins[line - 1] if self.origins and 0 < line <= len(self.origins) else None
        if origin is not None:
            node, node_line = origin
            core = self.label[self.label.index("("):]
            return node, max(node_line, 1), "узел #%s %s" % (node, core)
        return self.number, line + self.first_line - 1, self.label

    def where(self, line):
        """«стр. N» или у склейки RScript — «узел #K, стр. M»: для ссылок внутри текста находки."""
        number, shown, _label = self.place(line)
        if self.origins is not None and number != self.number:
            return "узел #%s, стр. %d" % (number, shown)
        return "стр. %d" % shown


class Script(object):
    """Разобранный скрипт."""

    def __init__(self, path, name, vo, links):
        self.path = path
        self.name = name
        self.vo = vo
        self.links = links or []
        self.variables = [v for v in vo.get("Variables", []) if v.get("Name")]
        self.globals = set(v["Name"] for v in self.variables if v.get("Global"))
        self.locals = set(v["Name"] for v in self.variables if not v.get("Global"))
        self.objects = set()
        for section in OBJECT_SECTIONS:
            for obj in vo.get(section, []) or []:
                name_value = obj.get("Name") or obj.get("name")
                if name_value:
                    self.objects.add(name_value)
        self.units = _units(vo, self.links)
        self.registered = None


def _describe(obj, section):
    kind = {
        "States": "состояние", "Dialogs": "диалог", "DialogMessages": "реплика",
        "DialogAnswers": "ответ", "Groups": "группа", "Ships": "корабль", "Planets": "планета",
        "Stars": "звезда", "Items": "предмет", "Operations": "блок",
    }.get(section, section)
    name = obj.get("Name") or ""
    if section == "DialogMessages" and obj.get("DMsg.Num") is not None:
        name = (name + " " if name else "") + "№%s" % obj.get("DMsg.Num")
    if section == "DialogAnswers" and obj.get("AMsg.Num") is not None:
        name = (name + " " if name else "") + "№%s" % obj.get("AMsg.Num")
    return ("%s %s" % (kind, name)).strip()


def _graph_units(vo, links):
    """Блоки исходника RScript со схемой: каждый — строка кода, какой её соберёт RScript
    (`rsongraph`), плюс код событий состояний (`OnActCode`)."""
    units = []
    actions = {}
    for item in rsongraph.build(vo, links):
        kind = item.kind
        unit = Unit(kind, item.code_type, item.root, item.owner, list(item.lines), refs=item.refs,
                    origins=list(item.origins))
        if item.code_type == "Turn" and item.owner.startswith("ответ"):
            actions[item.root] = unit
        units.append(unit)
    for unit in units:
        if unit.code_type == "DAnswer" and unit.number in actions:
            unit.partner = actions[unit.number]
    return units + _act_units(vo)


def _act_units(vo):
    """Код событий состояний (`OnActCode`): отдельный блок у каждого состояния."""
    units = []
    for state in vo.get("States", []) or []:
        text = state.get("OnActCode")
        if not isinstance(text, str) or not text.strip():
            continue
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        first = 1
        if lines and lines[0].lstrip().startswith("["):
            lines = lines[1:]
            first = 2
        if len(lines) == 1 and len(text) < 32 and ";" not in text:
            continue  # имя функции-обработчика, а не код
        units.append(Unit("act", "OnActCode", state.get("#"), _describe(state, "States"), lines, first))
        # код событий (OnActCode) движок при смене состояния не запускает — ссылку на состояние не ставим
    return units


def _units(vo, links):
    if rsongraph.is_graph(vo, links):
        return _graph_units(vo, links)
    by_number = {}
    for section, items in vo.items():
        if isinstance(items, list):
            for obj in items:
                if isinstance(obj, dict) and "#" in obj:
                    by_number[obj["#"]] = (section, obj)
    neighbours = {}
    for link in links:
        begin, end = link.get("Begin"), link.get("End")
        neighbours.setdefault(begin, []).append(end)
        neighbours.setdefault(end, []).append(begin)

    units = []
    op_units = {}
    for op in vo.get("Operations", []) or []:
        code = op.get("Code")
        if isinstance(code, str):
            code = code.replace("\r\n", "\n").split("\n")
        if not code:
            continue
        owners = []
        refs = []
        for other in neighbours.get(op.get("#"), []):
            found = by_number.get(other)
            if found and found[0] != "Operations":
                owners.append(_describe(found[1], found[0]))
                refs.append(found)
        code_type = op.get("Code.Type") or "Turn"
        kind = {"Global": "global", "Init": "init"}.get(code_type, "code")
        units.append(Unit(kind, code_type, op.get("#"), ", ".join(sorted(set(owners))[:2]), list(code),
                          refs=refs))
        op_units[op.get("#")] = units[-1]
    units += _act_units(vo)
    # вызов DText/DAnswer реплики и ответа: движок разбирает и связывает его вместе с остальным
    # кодом реплики (DialogMessage.Code, DialogAnswer.AnswerCode); rson-decompiler кладёт его
    # отдельно от кода (поле `_orig_dtext` / `_orig_danswer`), остальное — в связанную операцию.
    # Найдено сверкой с `sr script compile` (8б, шаг 5): `DText(Format(…, TextCorr2))`
    for section, field, code_type in (("DialogMessages", "_orig_dtext", "DText"),
                                      ("DialogAnswers", "_orig_danswer", "DAnswer")):
        for obj in vo.get(section, []) or []:
            text = obj.get(field)
            if not isinstance(text, str) or not text.strip():
                continue
            lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
            unit = Unit("code", code_type, obj.get("#"), _describe(obj, section), lines)
            # остальной код той же реплики (ответа) — операция, связанная с объектом; в движке
            # это один блок, и его объявления видны вызову DText (`int bonus_num` в коде реплики)
            for other in neighbours.get(obj.get("#"), []):
                if other in op_units:
                    unit.partner = op_units[other]
                    break
            units.append(unit)
    return units

