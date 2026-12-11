"""Исходник RScript (`.rson` со схемой узлов) — в те строки кода, какими RScript соберёт `.scr`.

Движок разбирает и связывает каждую строку кода `.scr` отдельно (`aScript.pas`, загрузка
скрипта): код запуска, инициализации, хода и начала диалогов скрипта, код хода каждого
состояния, код диалога, реплики, а у ответа — текст (`DAnswer`) и код действия. Объявление
видно только в своей строке и, если оно в коде инициализации, во всех (`InitCode.LocalVar`).

В исходнике код разбит на узлы схемы — операции (`Top`), условия (`Tif`) и циклы (`Twhile`),
связанные стрелками со своим состоянием, диалогом, репликой или ответом и между собой. RScript
при сборке проходит граф от каждого такого корня и склеивает узлы в одну строку. Как именно —
сверено с самим RScript 4.14f: 115 исходников зеркала Space Rangers Universe Sources собраны
RScript и сравнены со склейкой отсюда (12.10.2026, `knowledge/script-checks.md`):

* дети узла идут по положению на схеме — сверху вниз, на одной высоте слева направо;
* операция — её код (если он не кончается `;` или `}`, RScript дописывает `;`), за ним дети;
* условие — `if(условие) {`, дети, `}`; условие `1` — просто дети, без обёртки;
* цикл — `while(условие) {`, дети, `}`;
* стрелка в состояние — `ChangeState(номер); exit;`, в реплику — `DChange(номер); exit;`, в
  ответ — `DAdd(номер);`, в эфир — вызов `Ether(…)`, за ним — дети эфира;
* текст ответа — `DAnswer('имя~'+текст)`, у ответа без текста — `DAnswer('имя')`, у ответа без
  имени — только текст (вместо текста RScript ставит `CT("Script.<имя>.<N>")`);
* строка в кавычках может тянуться через несколько строк кода — RScript разбирает узел целиком;
* узел, до которого от корня ведут две дороги, попадает в строку дважды («проблема ромба»:
  объявление в таком узле движок увидит дважды и не разберёт код);
* `<выражение>` в строке кода и в тексте реплики, ответа, эфира становится аргументом
  `Format`: так RScript подставляет вызовы, индексы, арифметику и имена переменных — и
  переменных скрипта, и объявленных в его коде; `<br>`, `<color=…>`, `</color>` и прочие слова
  остаются текстом;
* узлы, к которым стрелок нет, — общий код скрипта своего типа (`Code.Type`: Global, Init,
  Turn, DialogBegin).

У каждой строки склейки известно, из какого узла и строки узла она пришла (`origins`): находки
показываются по узлам схемы, как их видит автор в RScript.
"""

import re

CODE_SECTIONS = ("Operations", "Statements", "Loops")
#: корни, от которых RScript собирает по строке кода: раздел RSON → (вид, как назвать)
ROOTS = (("States", "состояние"), ("Dialogs", "диалог"), ("DialogMessages", "реплика"),
         ("DialogAnswers", "ответ"))
#: общий код скрипта: тип узла → вид блока для проверок
SCRIPT_KINDS = {"Global": "global", "Init": "init"}
SCRIPT_ORDER = ("Global", "Init", "Turn", "DialogBegin")
#: порядок детей узла по виду (`Graph.children`)
CHILD_RANK = {"Operations": 0, "Ethers": 0.5, "Statements": 1, "Loops": 1, "DialogAnswers": 3,
              "DialogMessages": 4, "States": 5}

#: `<…>`, которые RScript оставляет текстом: их понимает сам движок при выводе (сверено с
#: RScript 4.14f — по корпусу ничего другого текстом не осталось: ни имён, ни чисел)
_TEXT_TAGS = {"br", "clr", "clrEnd", "Player", "PlayerFull", "Name(Player())", "ShortName(Player())"}
#: `</color>`, `<color=…>` — тоже разметка
_TAG = re.compile(r"^(?:/|[A-Za-z_]\w*\s*=(?!=))")
_PLACEHOLDER = re.compile(r"<([^<>]*)>")


class Glued(object):
    """Одна строка кода `.scr`, склеенная из узлов."""

    def __init__(self, kind, code_type, root, owner, refs=()):
        self.kind = kind            # global, init, code
        self.code_type = code_type  # Global, Init, Turn, DialogBegin, DText, DAnswer
        self.root = root            # номер корня (`#`) или None у общего кода скрипта
        self.owner = owner          # «состояние X», «реплика №3» или ""
        self.refs = list(refs)      # [(раздел RSON, объект)] — корень
        self.lines = []
        self.origins = []           # для каждой строки — (номер узла, строка узла) или None
        self.nodes = []             # номера узлов в порядке появления (с повторами)

    def add(self, text, origin=None):
        self.lines.append(text)
        self.origins.append(origin)


def unescape(text):
    """Как RScript снимает экранирование RSON: обратная косая перед обратной косой или кавычкой
    пропадает, остальные остаются (в RSON `'Spider\\\\\\'s'` — в `.scr` `'Spider\\'s'`;
    `'Tweaks\\RevolutionDelayed'` — без изменений)."""
    out = []
    i, n = 0, len(text)
    while i < n:
        if text[i] == "\\" and i + 1 < n and text[i + 1] in "\\'\"":
            out.append(text[i + 1])
            i += 2
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def code_text(obj):
    """Код узла как в RSON (экранирование снимает `convert_strings` — с учётом строк)."""
    code = obj.get("Code")
    if isinstance(code, list):
        code = "\n".join(code)
    return (code or "").replace("\r\n", "\n").replace("\r", "\n")


def _strip_comment_tail(text):
    """Текст без комментариев `//` и `/* */` (кавычки внутри строк учитываются)."""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "'\"":
            j = i + 1
            while j < n and text[j] not in "'\"":
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
            continue
        if text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def needs_semicolon(text):
    """RScript дописывает `;` за кодом операции, который не кончается `;` или `}`."""
    tail = _strip_comment_tail(text).rstrip()
    return bool(tail) and tail[-1] not in ";}"


def _convertible(expr):
    """Станет ли `<expr>` аргументом Format: всё, кроме разметки текста (`_TEXT_TAGS`,
    `</…>`, `<color=…>`)."""
    expr = expr.strip()
    return bool(expr) and expr not in _TEXT_TAGS and not _TAG.match(expr)


def format_literal(literal):
    """Строка RSON — как её запишет RScript: `'…'` без экранирования RSON, `"…"` (RScript
    уносит её текст в Lang и ставит `CT(…)`) — без кавычек и косых внутри. Подстановки
    `<выражение>` — вызов `Format(строка, "<0>", выражение, …)`."""
    quote, body = literal[0], literal[1:-1]
    args = []

    def repl(match):
        if not _convertible(match.group(1)):
            return match.group(0)
        args.append(unescape(match.group(1)).strip())
        return "<%d>" % (len(args) - 1)

    body = _PLACEHOLDER.sub(repl, body)
    if quote == '"':
        body = re.sub(r"[\\'\"]", "", body)
    else:
        body = unescape(body)
    text = "%s%s%s" % (quote, body, quote)
    if not args:
        return text
    parts = [text]
    for index, expr in enumerate(args):
        parts.append('"<%d>"' % index)
        parts.append(expr)
    return "Format(%s)" % ",".join(parts)


def convert_strings(line):
    """Строка кода RSON — как в `.scr`: строки по `format_literal`, остальное без экранирования
    RSON; комментарий `//` RScript не разбирает."""
    out = []
    i, n = 0, len(line)
    start = 0
    while i < n:
        c = line[i]
        if line.startswith("//", i):
            break
        if c in "'\"":
            j = i + 1
            while j < n and line[j] not in "'\"":
                j += 2 if line[j] == "\\" else 1
            if j >= n:  # строка продолжается на следующей — так и оставить
                break
            out.append(unescape(line[start:i]))
            out.append(format_literal(line[i:j + 1]))
            i = start = j + 1
            continue
        i += 1
    out.append(unescape(line[start:]))
    return "".join(out)


def convert_lines(lines):
    """Строки кода узла — как `convert_strings`, но строка в кавычках может тянуться через
    несколько строк кода: RScript разбирает код узла целиком (RevColonization —
    `AddPlanetNews('…<vplayername>.⏎…')` в `.scr` стал `Format(CT(…),"<0>",vplayername)`;
    сборки RScript 4.14f, 12.10.2026). Переводы строк остаются внутри строки, аргументы Format —
    за ней, поэтому строк столько же, сколько в узле."""
    text = "\n".join(lines)
    out = []
    i, n = 0, len(text)
    start = 0
    while i < n:
        c = text[i]
        if text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        if c in "'\"":
            j = i + 1
            while j < n and text[j] not in "'\"":
                j += 2 if text[j] == "\\" else 1
            if j >= n:  # строка без конца — так и оставить
                break
            out.append(unescape(text[start:i]))
            out.append(format_literal(text[i:j + 1]))
            i = start = j + 1
            continue
        i += 1
    out.append(unescape(text[start:]))
    return "".join(out).split("\n")


def text_call(function, text, head=""):
    """`DText(…)`, `DAnswer(…)` и текст эфира: подстановки — аргументы Format, сам текст —
    пустой строкой (для проверок важны только выражения; RScript кладёт на его место
    `CT("Script.<имя>.<N>")`). `head` — имя ответа: RScript приклеивает его перед текстом
    (`DAnswer('exit~'+Format(CT(…),"<0>",x))`), а у ответа без текста оставляет одно имя
    (`DAnswer('exit')`); у ответа без имени — только текст (сборки RScript 4.14f, 12.10.2026)."""
    args = [unescape(m.group(1)).strip() for m in _PLACEHOLDER.finditer(text or "") if _convertible(m.group(1))]
    value = "''"
    if args:
        parts = [value]
        for index, expr in enumerate(args):
            parts += ['"<%d>"' % index, expr]
        value = "Format(%s)" % ",".join(parts)
    if head:
        value = "'%s~'+%s" % (head, value) if text else "'%s'" % head
    return "%s(%s)" % (function, value) if function else value


class Graph(object):
    """Схема RSON: объекты по номерам, стрелки, номера в разделах."""

    def __init__(self, vo, links):
        self.vo = vo
        self.by_number = {}
        self.index = {}
        for section, items in vo.items():
            if not isinstance(items, list):
                continue
            position = 0
            for obj in items:
                if isinstance(obj, dict) and "#" in obj:
                    self.by_number[obj["#"]] = (section, obj)
                    self.index[obj["#"]] = position
                    position += 1
        self.outs = {}
        self.ins = {}
        for order, link in enumerate(links or ()):
            begin, end = link.get("Begin"), link.get("End")
            if begin not in self.by_number or end not in self.by_number:
                continue
            self.outs.setdefault(begin, []).append((order, end, link))
            self.ins.setdefault(end, []).append(begin)

    def pos(self, number):
        """Положение узла на схеме (y, x)."""
        obj = self.by_number[number][1]
        return _num(obj.get("Pos.y")), _num(obj.get("Pos.x"))

    def children(self, number):
        """Дети узла [(номер, стрелка)] в том порядке, в каком RScript их склеит (`CHILD_RANK`):
        операции и эфир, затем условия и циклы — по положению на схеме (сверху вниз, слева
        направо), затем ответы, реплики и состояния — по номеру в своём разделе."""
        def key(item):
            section = self.by_number[item[1]][0]
            rank = CHILD_RANK.get(section, len(CHILD_RANK))
            if section in CODE_SECTIONS or section == "Ethers":
                return (rank,) + self.pos(item[1]) + (item[0],)
            return (rank, self.index[item[1]], 0, item[0])

        return [(end, link) for order, end, link in sorted(self.outs.get(number, []), key=key)]

    def is_code(self, number):
        return self.by_number.get(number, (None,))[0] in CODE_SECTIONS


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _emit_children(graph, number, depth, out, path):
    for child, link in graph.children(number):
        _emit(graph, child, depth, out, path, link)


def _emit(graph, number, depth, out, path, link=None):
    section, obj = graph.by_number[number]
    kind = obj.get("Type")
    pad = "  " * depth
    if section in CODE_SECTIONS:
        if number in path:  # петля на схеме: RScript такую не соберёт, обход здесь кончается
            return
        path = path + (number,)
        out.nodes.append(number)
    if section == "Operations":
        text = code_text(obj)
        lines = text.split("\n")
        for index, line in enumerate(convert_lines(lines), 1):
            out.add(pad + line, (number, index))
        if needs_semicolon(text):
            out.add(pad + ";", (number, len(lines)))
        _emit_children(graph, number, depth, out, path)
    elif section in ("Statements", "Loops"):
        cond = code_text(obj).strip("\n")
        if kind != "Twhile" and cond.strip() == "1":
            _emit_children(graph, number, depth, out, path)
            return
        word = "while" if kind == "Twhile" or section == "Loops" else "if"
        lines = convert_lines(cond.split("\n"))
        out.add(pad + word + "(" + lines[0], (number, 1))
        for index, line in enumerate(lines[1:], 2):
            out.add(pad + line, (number, index))
        out.add(pad + ") {", (number, len(lines)))
        _emit_children(graph, number, depth + 1, out, path)
        out.add(pad + "}")
    elif section == "States":
        # стрелка «состояние → состояние» (TStateLink) несёт своё условие перехода
        expr = (link or {}).get("Expr") if (link or {}).get("Type") == "TStateLink" else None
        if isinstance(expr, str) and expr.strip():
            out.add(pad + "if(" + convert_strings(expr) + ") {", (number, 0))
            out.add(pad + "  ChangeState(%d);" % graph.index[number])
            out.add(pad + "  exit;")
            out.add(pad + "}")
            return
        out.add(pad + "ChangeState(%d);" % graph.index[number])
        out.add(pad + "exit;")
    elif section == "DialogMessages":
        out.add(pad + "DChange(%d);" % graph.index[number])
        out.add(pad + "exit;")
    elif section == "DialogAnswers":
        out.add(pad + "DAdd(%d);" % graph.index[number])
    elif section == "Ethers":
        args = [str(obj.get("Ether.Type") or 0), "'%s'" % (obj.get("Unique") or ""),
                text_call(None, obj.get("Msg"))]
        args += [str(obj.get(field)).strip() for field in ("Ship1", "Ship2", "Ship3")
                 if str(obj.get(field) or "").strip()]
        out.add(pad + "Ether(%s);" % ",".join(args))
        # узлы за эфиром RScript собирает дальше той же строкой (RevMerchants: операция
        # `vBeginTalk=2; vStartTM=1; AllShipOut();` после эфира — в коде хода `.scr`)
        if number not in path:
            _emit_children(graph, number, depth, out, path + (number,))


def _describe(section, obj, kind):
    name = obj.get("Name") or ""
    if section == "DialogMessages" and obj.get("DMsg.Num") is not None:
        name = (name + " " if name else "") + "№%s" % obj.get("DMsg.Num")
    if section == "DialogAnswers" and obj.get("AMsg.Num") is not None:
        name = (name + " " if name else "") + "№%s" % obj.get("AMsg.Num")
    return ("%s %s" % (kind, name)).strip()


def is_graph(vo, links):
    """Схема автора, а не плоский RSON декомпилятора: есть условия или циклы, стрелка между
    узлами кода, корень с несколькими узлами кода или узел кода, к которому стрелка ведёт из
    условия, операции или эфира."""
    if vo.get("Statements") or vo.get("Loops"):
        return True
    graph = Graph(vo, links)
    for number, outs in graph.outs.items():
        targets = [end for _, end, _ in outs if graph.is_code(end)]
        if graph.is_code(number) and outs:
            return True
        if len(targets) > 1:
            return True
    return False


def build(vo, links):
    """Строки кода `.scr`, которые RScript соберёт из схемы: [Glued]."""
    graph = Graph(vo, links)
    result = []
    for section, kind in ROOTS:
        for obj in vo.get(section, []) or []:
            number = obj.get("#")
            owner = _describe(section, obj, kind)
            if section == "DialogAnswers":
                # текст ответа — отдельная строка (DAnswer), код действия — отдельная
                text = obj.get("_orig_danswer")
                answer = Glued("code", "DAnswer", number, owner, [(section, obj)])
                if isinstance(text, str) and text.strip():
                    for line in text.replace("\r\n", "\n").split("\n"):
                        answer.add(line)
                else:
                    answer.add(text_call("DAnswer", obj.get("Msg"), obj.get("Name") or ""))
                result.append(answer)
            unit = Glued("code", "Turn", number, owner, [(section, obj)])
            if section == "DialogMessages":
                text = obj.get("_orig_dtext")
                if isinstance(text, str) and text.strip():
                    for line in text.replace("\r\n", "\n").split("\n"):
                        unit.add(line)
                    unit.add(";")
                elif obj.get("Msg") is not None:
                    unit.add(text_call("DText", obj.get("Msg")) + ";")
            _emit_children(graph, number, 0, unit, (number,))
            if unit.lines:
                result.append(unit)
    sources = {}
    for section in CODE_SECTIONS:
        for obj in vo.get(section, []) or []:
            if obj.get("#") in graph.ins:
                continue
            sources.setdefault(obj.get("Code.Type") or "Turn", []).append(obj)
    for code_type in sorted(sources, key=lambda t: (SCRIPT_ORDER.index(t) if t in SCRIPT_ORDER else 9, t)):
        unit = Glued(SCRIPT_KINDS.get(code_type, "code"), code_type, None, "")
        for obj in sorted(sources[code_type], key=lambda o: graph.pos(o["#"])):
            _emit(graph, obj["#"], 0, unit, ())
        if unit.lines:
            result.append(unit)
    return result
