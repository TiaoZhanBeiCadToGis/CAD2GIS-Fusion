"""Narrow extension installer; no QGIS runtime or user plugin writes."""
import importlib.util,tempfile,unittest,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
spec=importlib.util.spec_from_file_location('ftth_builder',ROOT/'project/scripts/build_ftth_extension.py')
builder=importlib.util.module_from_spec(spec)
if spec.loader:spec.loader.exec_module(builder)

class PackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='fw-ftth-package-');self.root=Path(self.temp.name);self.target=self.root/'plugin';self.target.mkdir()
        (self.target/'plugin.py').write_text('class Plugin:\n    def initGui(self):\n        self.original_init()\n\n    def unload(self):\n        self.original_unload()\n','utf8')
        (self.target/'metadata.txt').write_text('version=1.5.99\n','utf8');(self.target/'engine').mkdir();(self.target/'engine/solver.py').write_text('protected=1','utf8')
    def tearDown(self):self.temp.cleanup()
    def test_only_extension_files_and_hooks_change_idempotently(self):
        package=builder.prepare(ROOT,self.target,self.root/'package');result=builder.apply(package,self.target)
        self.assertTrue(result['protected_unchanged']);self.assertEqual((self.target/'metadata.txt').read_text(),'version=1.5.99\n')
        once=(self.target/'plugin.py').read_bytes();p2=builder.prepare(ROOT,self.target,self.root/'p2');builder.apply(p2,self.target)
        self.assertEqual(once,(self.target/'plugin.py').read_bytes());self.assertEqual(once.decode().splitlines().count('        register_ftth(self)'),1)
        self.assertTrue((self.target/'engine/cad2gis/ftth/schema.json').exists())
    def test_concurrent_entrypoint_or_protected_edits_refuse_before_writes(self):
        p=builder.prepare(ROOT,self.target,self.root/'package');(self.target/'plugin.py').write_text('# updated by other chat\n','utf8')
        with self.assertRaises(RuntimeError):builder.apply(p,self.target)
        self.assertFalse((self.target/'ftth_extension.py').exists())
    def test_concurrent_solver_edit_refuses_even_if_entrypoint_unchanged(self):
        p=builder.prepare(ROOT,self.target,self.root/'package');(self.target/'engine/solver.py').write_text('protected=2','utf8')
        with self.assertRaises(RuntimeError):builder.apply(p,self.target)
        self.assertFalse((self.target/'ftth_extension.py').exists())

if __name__=='__main__':unittest.main(verbosity=2)
