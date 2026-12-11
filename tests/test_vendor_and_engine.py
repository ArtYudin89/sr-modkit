"""Проверки согласованности script.engine (аудит 10.12.2026, B2-1) и vendor/srscript (B2-2)."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from srmod import build as buildmod  # noqa: E402
from srmod import doctor as doctormod  # noqa: E402
from srmod import verify as verifymod  # noqa: E402


class VendorAndEngineTests(unittest.TestCase):
    def test_verify_hint_does_not_suggest_nonexistent_engine_flag(self):
        text = Path(verifymod.__file__).read_text(encoding='utf-8')
        self.assertNotIn('--engine rson', text)

    def test_build_rejects_unknown_engine(self):
        class FakeCfg:
            project = {'name': 'Demo', 'script': {'engine': 'rson'}}
            src_dir = ROOT

        with self.assertRaises(buildmod.BuildError) as ctx:
            buildmod.build(FakeCfg(), verbose=False)
        self.assertIn('rsmc | scr | none', str(ctx.exception))

    def test_srscript_vendor_probe_and_gitattributes(self):
        gitattr = ROOT / 'srmod' / 'vendor' / 'srscript' / '.gitattributes'
        self.assertTrue(gitattr.is_file())
        self.assertIn('* -text', gitattr.read_text(encoding='utf-8'))
        status = doctormod.probe_srscript()
        self.assertIn('копия из sr-lab', status)
        self.assertNotIn('нет .gitattributes', status)
        self.assertNotIn('разошёлся со штампом', status)


if __name__ == '__main__':
    unittest.main()
