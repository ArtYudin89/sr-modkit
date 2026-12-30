"""`srmod watch`: после неудачной сборки цикл не пересобирает неизменённые исходники
каждую секунду (аудит 21.10.2026, F1021-modkit-cli-1).

    python -m unittest discover -s tests
"""
import contextlib
import io
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from srmod import watch  # noqa: E402
from srmod.build import BuildError  # noqa: E402


class WatchLoopTest(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.temp, True)
        (self.temp / 'src').mkdir()
        (self.temp / 'srmod.json').write_text('{"name": "Demo"}\n', encoding='utf-8')
        self.src_file = self.temp / 'src' / 'main.rsm'
        self.src_file.write_text('v1\n', encoding='utf-8')
        self.cfg = types.SimpleNamespace(root=self.temp)

    def _run_with_ticks(self, build_fn, on_tick):
        ticks = {'n': 0}

        def fake_sleep(_interval):
            ticks['n'] += 1
            if not on_tick(ticks['n']):
                raise KeyboardInterrupt()

        out = io.StringIO()
        with mock.patch.object(watch.time, 'sleep', side_effect=fake_sleep):
            with contextlib.redirect_stdout(out):
                watch.run_watch(self.cfg, build_fn, interval=0.01)
        return out.getvalue()

    def test_failed_build_does_not_loop(self):
        calls = []

        def build_fn():
            calls.append(self.src_file.read_text(encoding='utf-8'))
            raise BuildError('syntax error')

        out = self._run_with_ticks(build_fn, lambda tick: tick <= 3)
        self.assertEqual(len(calls), 1)
        self.assertIn('error: syntax error', out)
        self.assertEqual(watch.load_state(self.temp), {})

    def test_rebuild_after_fix_and_then_idle(self):
        calls = []

        def build_fn():
            text = self.src_file.read_text(encoding='utf-8')
            calls.append(text)
            if 'bad' in text:
                raise BuildError('bad code')

        self.src_file.write_text('bad\n', encoding='utf-8')

        def on_tick(tick):
            if tick == 2:
                self.src_file.write_text('good\n', encoding='utf-8')
            return tick <= 4

        out = self._run_with_ticks(build_fn, on_tick)
        self.assertEqual(calls, ['bad\n', 'good\n'])
        self.assertIn('изменилось: src/main.rsm', out)
        self.assertIn('OK: собрано', out)
        self.assertEqual(watch.load_state(self.temp).get('hashes'), watch.hash_sources(self.temp))

    def test_failed_rebuild_after_success_preserves_state_and_does_not_loop(self):
        calls = []

        def build_fn():
            text = self.src_file.read_text(encoding='utf-8')
            calls.append(text)
            if 'broken' in text:
                raise BuildError('broken')

        good_hashes = watch.hash_sources(self.temp)

        def on_tick(tick):
            if tick == 1:
                self.src_file.write_text('broken\n', encoding='utf-8')
            return tick <= 4

        self._run_with_ticks(build_fn, on_tick)
        self.assertEqual(calls, ['v1\n', 'broken\n'])
        # state.json должен хранить последнее успешное состояние, а не провальное
        self.assertEqual(watch.load_state(self.temp).get('hashes'), good_hashes)

    def test_edit_during_failed_build_triggers_retry(self):
        calls = []

        def build_fn():
            text = self.src_file.read_text(encoding='utf-8')
            calls.append(text)
            if text == 'v1\n':
                # автор сохранил правку, пока шла долгая неудачная сборка
                self.src_file.write_text('v2\n', encoding='utf-8')
                raise BuildError('failed on v1')

        self._run_with_ticks(build_fn, lambda tick: tick <= 3)
        self.assertEqual(calls, ['v1\n', 'v2\n'])
        self.assertEqual(watch.load_state(self.temp).get('hashes'), watch.hash_sources(self.temp))

    def test_once_builds_once_and_exits(self):
        calls = []
        with mock.patch.object(watch.time, 'sleep', side_effect=AssertionError('must not sleep')):
            with contextlib.redirect_stdout(io.StringIO()):
                watch.run_watch(self.cfg, lambda: calls.append(1), interval=0.01, once=True)
        self.assertEqual(calls, [1])


if __name__ == '__main__':
    unittest.main()
