"""Read-only author checks. Uses our BlockPar reader; never runs a compiler.

Findings keep the existing lint (path, line, severity, message) contract.
Retained *.import.rson files are references for verify, not build inputs.
"""
import collections
import json
import ntpath
import os
import re
import struct
import sys
from pathlib import Path

from .build import (BuildError, _decode_datnik, assert_not_utf8_datnik,
                    assert_rsm_is_utf8, project_scripts)
from .dsl import ERROR, WARN
from .vendor import srblockpar


def _problem(out, path, rule, message, severity=ERROR, line=1):
    out.append((path, line, severity, f'[{rule}] {message}'))


def _objects(document):
    for group in document.get('Visual.Objects', []):
        if not isinstance(group, dict):
            raise ValueError('элемент Visual.Objects должен быть объектом')
        for section, nodes in group.items():
            if isinstance(nodes, list):
                for node in nodes:
                    if not isinstance(node, dict):
                        raise ValueError(f'{section}: узел должен быть объектом')
                    yield section, node


def _integer(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError('ожидалось целое число')
    return int(value)


def _header(path, document, root, out):
    for key, expected in (('FileID', 573785173), ('FileVersion', 8)):
        if document.get(key) != expected:
            _problem(out, path, 'rson-header', f'{key}: ожидалось {expected}')
    name = document.get('ScriptName')
    if not isinstance(name, str) or not name:
        _problem(out, path, 'rson-header', 'ScriptName не задан', WARN)
    elif name.casefold() != path.stem.removesuffix('.import').casefold():
        _problem(out, path, 'rson-header', f'ScriptName={name} отличается от имени файла', WARN)
    # CLI overrides these paths. A foreign editor path is a warning, not a
    # build error; a retained import is never opened by lint or compiled here.
    for key in ('ScriptFileOut', 'ScriptTextOut', 'LangDatIn', 'LangDatOut',
                'MainDatIn', 'MainDatOut', 'CacheDatIn', 'CacheDatOut'):
        value = document.get(key)
        if not value:
            continue
        if not isinstance(value, str):
            _problem(out, path, 'rson-header', f'{key} должен быть строкой')
            continue
        candidate = ntpath.normcase(ntpath.abspath(ntpath.join(str(path.parent), value)))
        base = ntpath.normcase(ntpath.abspath(str(root)))
        try:
            inside = ntpath.commonpath((base, candidate)) == base
        except ValueError:
            inside = False
        if not inside:
            _problem(out, path, 'rson-header',
                     f'{key} указывает вне проекта: {value} (CLI сборки заменяет путь)', WARN)
    if document.get('ExportLangTxt') or document.get('ExportLangDat'):
        value = document.get('LangDatIn')
        if not isinstance(value, str) or not value:
            _problem(out, path, 'rson-header', 'ExportLang включён при пустом LangDatIn', WARN)


def _structure(path, document, out):
    nodes = list(_objects(document))
    ids = []
    for section, node in nodes:
        try:
            ids.append(_integer(node.get('#')))
        except (ValueError, TypeError):
            _problem(out, path, 'rson-node', f'{section}: неверный номер #={node.get("#")!r}')
    counts = collections.Counter(ids)
    repeated = [n for n, count in counts.items() if count > 1]
    if repeated:
        _problem(out, path, 'rson-node', f'повторные номера узлов: {repeated[:10]}')
    if set(ids) != set(range(len(ids))):
        _problem(out, path, 'rson-node', 'номера узлов должны образовывать 0..N-1 без повторов')
    existing = set(ids)
    for _section, node in nodes:
        try:
            parent = _integer(node.get('Parent', -1))
            if parent != -1 and parent not in existing:
                raise ValueError('нет такого узла')
        except (ValueError, TypeError):
            _problem(out, path, 'rson-node', f'узел #{node.get("#")}: неверный Parent={node.get("Parent")!r}')
    links = document.get('Visual.Links', [])
    if not isinstance(links, list):
        raise ValueError('Visual.Links должен быть массивом')
    for link in links:
        if not isinstance(link, dict):
            raise ValueError('элемент Visual.Links должен быть объектом')
        for key in ('Begin', 'End'):
            try:
                if _integer(link.get(key)) not in existing:
                    raise ValueError('нет такого узла')
            except (ValueError, TypeError):
                _problem(out, path, 'rson-link', f'{key}={link.get(key)!r}: нет такого узла')


def _language(path, document, languages, primary_dir, out):
    ec = document.get('BlockPar.EC', [])
    if not isinstance(ec, list):
        raise ValueError('BlockPar.EC должен быть массивом')
    archived = path.name.lower().endswith('.import.rson')
    if ec and not languages and not archived:
        _problem(out, path, 'rson-lang', 'EC не сверены: нет читаемого Lang.txt/Lang.dat', WARN)
    elif ec and not archived and not any(p.parent == primary_dir for p, _tree in languages):
        _problem(out, path, 'rson-lang',
                 'тексты EC не сверены: нет читаемого Lang основного языка из primary_lang', WARN)
    total = document.get('BlockPar.EC.Total.Strings')
    if total is not None and total != len(ec):
        _problem(out, path, 'rson-lang', f'BlockPar.EC.Total.Strings={total!r}, строк: {len(ec)}', WARN)
    seen = set()
    for row in ec:
        if not isinstance(row, dict):
            raise ValueError('элемент BlockPar.EC должен быть объектом')
        try:
            number = _integer(row.get('#'))
            if number < 0:
                raise ValueError('отрицательный номер')
        except (ValueError, TypeError):
            _problem(out, path, 'rson-lang', f'неверный номер строки: {row.get("#")!r}')
            continue
        if number in seen:
            _problem(out, path, 'rson-lang', f'номер строки {number} повторён')
        seen.add(number)
        # rsmc regenerates keys; an archived import need not match src/Lang.
        if archived:
            continue
        value = row.get('String', '')
        if not isinstance(value, str):
            _problem(out, path, 'rson-lang', f'строка {number}: String должен быть строкой')
            continue
        key = f'Script.{document.get("ScriptName", "")}.{number}'
        for lang_path, tree in languages:
            actual = tree.get(key)
            if actual is None and value:
                _problem(out, path, 'rson-lang', f'{lang_path}: нет {key}')
            elif (lang_path.parent == primary_dir and actual is not None
                  and actual.strip() != value.strip()):
                _problem(out, path, 'rson-lang', f'{lang_path}: {key} отличается от исходника', WARN)
    if not archived:
        from .vendor.srscript import lexer
        # Only explicit CT calls; arbitrary prose and dynamic keys cannot prove
        # that a translation is required. Inspect code-bearing fields only.
        keys = set()
        for _section, node in _objects(document):
            for field in ('Code', 'OnActCode'):
                code = node.get(field, '')
                code = '\n'.join(code) if isinstance(code, list) and all(isinstance(s, str) for s in code) else code
                if isinstance(code, str):
                    tokens = lexer.lex(code).tokens
                    for i in range(len(tokens) - 3):
                        call, opening, literal, closing = tokens[i:i + 4]
                        if (call.kind == 'name' and call.text == 'CT' and opening.text == '('
                                and literal.kind == 'str' and closing.text == ')'
                                and re.fullmatch(r'Script\.\w+\.\d+', literal.text)):
                            keys.add(literal.text)
        if keys and not languages:
            _problem(out, path, 'rson-lang', 'CT не сверены: нет читаемого Lang.txt/Lang.dat', WARN)
        for key in sorted(keys):
            for lang_path, tree in languages:
                if tree.get(key) is None:
                    _problem(out, path, 'rson-lang', f'{lang_path}: нет ключа CT {key}', WARN)


def _dat_sources(cfg, out):
    trees = {}
    cfg_dir = cfg.src_dir / 'CFG'
    inputs = sorted(cfg_dir.rglob('*')) if cfg_dir.is_dir() else []
    module_info = cfg.src_dir / 'ModuleInfo.txt'
    if module_info.is_file():
        inputs.append(module_info)
    for path in inputs:
        if not path.is_file() or path.suffix.lower() not in ('.txt', '.dat'):
            continue
        try:
            if path.suffix.lower() == '.dat':
                tree = srblockpar.read_dat(path).tree
            else:
                raw = path.read_bytes()
                assert_not_utf8_datnik(path, raw)
                text, _enc = _decode_datnik(raw)
                tree = srblockpar.parse_text(text)
            trees[path] = tree
        except (OSError, ValueError, BuildError) as exc:
            _problem(out, path, 'dat-source', str(exc))
    for path, tree in trees.items():
        if path.suffix.lower() != '.txt':
            continue
        binary = path.with_suffix('.dat')
        if binary in trees and list(tree.walk()) != list(trees[binary].walk()):
            _problem(out, path, 'txt-dat', f'{binary.name}: дерево отличается от .txt', WARN)
    return trees


def _installed_modules(mods):
    """Visit grouping directories, stopping at recognized mod roots.

    Recognition follows resource/NoNormalResources boundaries of the game
    loader. A ModuleInfo in a grouping folder alone does not end recursion.
    """
    for current, directories, _files in os.walk(mods):
        directories.sort()
        folder = Path(current)
        if folder == mods:
            continue  # the game starts by testing children of Mods
        common = any((folder / name).is_file()
                     for name in ('install.txt', 'CFG/Main.dat', 'CFG/CacheData.dat'))
        language = (any(p.is_file() for p in folder.glob('install_?*.txt'))
                    or any(p.is_file() for p in (folder / 'CFG').glob('*/Lang.dat')))
        recognized = common or language
        module = folder / 'ModuleInfo.txt'
        tree = None
        if module.is_file():
            try:
                text, _enc = _decode_datnik(module.read_bytes())
                tree = srblockpar.parse_text(text)
                recognized = recognized or tree.get('NoNormalResources') is not None
            except (OSError, ValueError):
                pass
        if recognized:
            directories[:] = []
            if tree is not None:
                yield module, tree


def _module_names(cfg, trees, out):
    info_path = cfg.src_dir / 'ModuleInfo.txt'
    info = trees.get(info_path)
    if info is None:
        return
    name = info.get('Name')
    if not name:
        _problem(out, info_path, 'module-name', 'нет Name: другие моды не смогут сослаться на мод', WARN)
    refs = {key: [s.strip() for s in (info.get(key) or '').split(',') if s.strip()]
            for key in ('Dependence', 'Conflict')}
    for key, names in refs.items():
        if name and name in names:
            _problem(out, info_path, 'module-name', f'{key} ссылается на собственный Name={name}')
    for reference in sorted(set(refs['Dependence']) & set(refs['Conflict'])):
        _problem(out, info_path, 'module-name', f'{reference} указан и в Dependence, и в Conflict')
    if not any(refs.values()):
        return
    game = cfg.tool('game')
    mods = Path(game) / 'Mods' if game else None
    if mods is None or not mods.is_dir():
        _problem(out, info_path, 'module-name', 'Name зависимостей/конфликтов не сверены: каталог игры не найден', WARN)
        return
    installed = collections.defaultdict(list)
    for module, tree in _installed_modules(mods):
        candidate = (tree.get('Name') or '').strip()
        if candidate:
            installed[candidate].append(module)
    for key, names in refs.items():
        for reference in names:
            if reference == name:
                continue  # already diagnosed as a self-reference
            matches = installed.get(reference, [])
            if not matches:
                _problem(out, info_path, 'module-name', f'{key}={reference}: в Mods нет такого Name', WARN)
            elif len(matches) > 1:
                _problem(out, info_path, 'module-name', f'{key}={reference}: Name неоднозначен ({len(matches)} модов)', WARN)


def _resource_inventory(cfg, out):
    """Expected build names, including generated media and unpacked packages."""
    files = set()
    packages = []
    declared = {str(p).replace('\\', '/').strip('/').lower()
                for p in (cfg.project.get('packages') or [])}
    for path in sorted(cfg.src_dir.rglob('*')):
        rel = path.relative_to(cfg.src_dir).as_posix().lower()
        parts = rel.split('/')
        # Only declared source packages are assembled by build. Their members
        # occupy the VFS root, not the on-disk *.pkg.src directory.
        for i, part in enumerate(parts):
            if part.endswith('.pkg.src'):
                prefix = '/'.join(parts[:i + 1])
                rel = '/'.join(parts[i + 1:]) if prefix in declared else ''
                if (path.is_dir() and prefix == path.relative_to(cfg.src_dir).as_posix().lower()
                        and prefix in declared):
                    files.add(prefix[:-4])
                break
        if not rel:
            continue
        if any(part.endswith(('.gai.src', '.hai.src')) for part in rel.split('/')[:-1]):
            continue  # frames are inputs, not individual build resources
        if path.is_dir():
            for suffix in ('.gai.src', '.hai.src'):
                if rel.endswith(suffix):
                    files.add(rel[:-4])
            continue
        if rel.endswith(('.rsm', '.rson', '.gi.json', '.png.json', '.gai.json', '.hai.json', '.times.json')):
            continue
        if rel.endswith('.png'):
            native = path.with_suffix('.png.json')
            try:
                keep = native.is_file() and json.loads(native.read_text(encoding='utf-8')).get('raw')
            except (OSError, ValueError, AttributeError):
                keep = False
            if not keep:
                rel = rel[:-4] + '.gi'
        files.add(rel)
        if rel.endswith('.pkg'):
            packages.append(path)
    try:
        for script in project_scripts(cfg):
            if script['engine'] != 'none':
                files.add(f'data/script/{script["name"]}.scr'.lower())
    except BuildError as exc:
        _problem(out, cfg.root / 'srmod.json', 'project', str(exc))
    if packages:
        decompiler = cfg.tool('decompiler')
        if not decompiler:
            _problem(out, packages[0], 'pkg-index', 'содержимое .pkg не проверено: decompiler не найден', WARN)
        else:
            directory = str(Path(decompiler).resolve())
            if directory not in sys.path:
                sys.path.insert(0, directory)
            try:
                import srpkg
                for package in packages:
                    try:
                        _raw, items = srpkg.load_pkg(package)
                        files.update(name.replace('\\', '/').lower()
                                     for name, _item, is_dir in srpkg._walk(items) if not is_dir)
                    except (OSError, ValueError, IndexError, RecursionError, struct.error) as exc:
                        _problem(out, package, 'pkg-index', f'не удалось прочитать индекс: {exc}')
            except ImportError as exc:
                _problem(out, packages[0], 'pkg-index', f'не удалось загрузить srpkg: {exc}', WARN)
    return files


def _resources(cfg, trees, out):
    caches = [(p, t) for p, t in trees.items() if p.stem.lower() == 'cachedata']
    inventory = _resource_inventory(cfg, out)
    install = (cfg.project.get('install') or '').replace('\\', '/').strip('/').lower()
    for path, tree in caches:
        for key, value in tree.walk():
            if not isinstance(value, str) or not value.strip():
                continue
            target = value.strip().replace('\\', '/').lower()
            own = target.startswith('$install$/') or (install and target.startswith(install + '/'))
            if target.startswith('$install$/'):
                relative = target[len('$install$/'):]
            elif install and target.startswith(install + '/'):
                relative = target[len(install) + 1:]
            else:
                relative = target
            # External game resources cannot be declared missing merely because
            # they are outside this project; they may be mounted from game PKGs.
            if relative in inventory or target in inventory:
                continue
            if own:
                _problem(out, path, 'cache-resource', f'{key}: ресурс мода не найден: {value}', WARN)


def _script_pair(cfg, path, document, out):
    from .vendor.srscript import rsonscr, source

    name = document.get('ScriptName')
    binary = rsonscr.sibling_scr(str(path), name if isinstance(name, str) else None)
    if not binary:
        return
    decompiler_dir = cfg.tool('decompiler')
    if not decompiler_dir:
        _problem(out, path, 'rson-scr', 'пара не сверена: decompiler не найден', WARN)
        return
    directory = str(Path(decompiler_dir).resolve())
    if directory not in sys.path:
        sys.path.insert(0, directory)
    try:
        import decompiler
        vo, links = decompiler.parse(Path(binary).read_bytes(), {})
        original = source.Script(str(path), name or path.stem,
                                 document['Visual.Objects'][0], document.get('Visual.Links', []))
        compiled = source.Script(str(binary), Path(binary).stem, vo, links)
        result = rsonscr.compare(original, binary, compiled)
    except Exception as exc:  # binary readers also have format-specific exceptions
        _problem(out, path, 'rson-scr', f'пара не сверена: {exc}', WARN)
        return
    if result.status == 'unknown':
        _problem(out, path, 'rson-scr', f'пара не сверена: {result.why}', WARN)
    elif result.status == 'differs':
        _problem(out, path, 'rson-scr', result.message(), WARN)
    elif result.reader_trouble:
        _problem(out, path, 'rson-scr', 'разобранный код совпал; часть SCR проверена по сырым строкам', WARN)


def audit_sources(cfg):
    out = []
    if not cfg.src_dir.is_dir():
        _problem(out, cfg.src_dir, 'project', 'каталог src не найден')
        return out
    trees = _dat_sources(cfg, out)
    languages = [(p, t) for p, t in trees.items() if p.stem.lower() == 'lang']
    # Prefer text source when a stale binary copy is next to it.
    languages = [(p, t) for p, t in languages
                 if p.suffix.lower() == '.txt' or p.with_suffix('.txt') not in trees]
    # Use exactly the same project setting as stage_lang in build.py. Missing
    # or unavailable primary languages are reported rather than guessed.
    primary = cfg.project.get('primary_lang')
    primary_dir = cfg.src_dir / 'CFG' / primary if isinstance(primary, str) and primary else None
    for path in sorted(cfg.src_dir.rglob('*.rson')):
        try:
            document = json.loads(path.read_text(encoding='utf-8-sig'))
            if not isinstance(document, dict):
                raise ValueError('корень rson должен быть объектом')
            _header(path, document, cfg.root, out)
            _structure(path, document, out)
            _language(path, document, languages, primary_dir, out)
            _script_pair(cfg, path, document, out)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            _problem(out, path, 'rson-format', str(exc))
    for path in sorted(cfg.src_dir.rglob('*.rsm')):
        try:
            assert_rsm_is_utf8(path)
        except (OSError, BuildError) as exc:
            _problem(out, path, 'rsm-encoding', str(exc))
    _module_names(cfg, trees, out)
    _resources(cfg, trees, out)
    return out
