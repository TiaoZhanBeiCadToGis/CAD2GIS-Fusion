"""The distributable must work without an installed development plugin."""
import importlib.util,tempfile,unittest,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]

class ReleaseTests(unittest.TestCase):
    def builder(self):
        spec=importlib.util.spec_from_file_location('release_builder',ROOT/'project/scripts/build_qgis_release.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
    def test_real_archive_contains_ftth_and_solver_from_canonical_sources(self):
        builder=self.builder()
        with tempfile.TemporaryDirectory(prefix='fw160-zip-') as folder:
            archive=builder.build_package(ROOT,Path(folder)/'FiberWeave-QGIS.zip')
            with zipfile.ZipFile(archive) as z:
                names=z.namelist()
                self.assertEqual([n for n in names if n.endswith('/metadata.txt')],['fiberweave/metadata.txt'])
                for name in builder.REQUIRED:self.assertIn('fiberweave/'+name,names)
                self.assertNotIn('fiberweave/surveys/multisource/Plan/project.json',names)
                self.assertEqual(z.read('fiberweave/engine/cad2gis/ftth/schema.json'),(ROOT/'project/cad2gis/ftth/schema.json').read_bytes())
                self.assertEqual(z.read('fiberweave/engine/cold_runtime/multisource_runtime/generic_project_job.py'),(ROOT/'project/runtime/cold_runtime/multisource_runtime/generic_project_job.py').read_bytes())
                self.assertFalse(any('__pycache__' in n or n.endswith(('.pyc','.onnx','.env','.log')) for n in names))
    def test_missing_ftth_schema_fails_before_archive_is_written(self):
        builder=self.builder()
        with tempfile.TemporaryDirectory(prefix='fw160-missing-') as folder:
            dest=Path(folder)/'missing.zip'
            with self.assertRaisesRegex(ValueError,'Incomplete release'):builder.build_package(Path(folder),dest)
            self.assertFalse(dest.exists())

if __name__=='__main__':unittest.main()
