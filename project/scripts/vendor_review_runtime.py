"""Bundle portable HTTP dependencies; use QGIS' native geospatial/Pydantic stack."""
from importlib import metadata, util
from pathlib import Path
import shutil
import sys

PACKAGES = {'fastapi':'fastapi','starlette':'starlette','anyio':'anyio','sniffio':'sniffio',
            'uvicorn':'uvicorn','h11':'h11','click':'click','annotated_doc':'annotated-doc',
            'idna':'idna','typing_extensions':'typing_extensions'}


def vendor(destination):
    root=Path(destination)
    for module,distribution in PACKAGES.items():
        spec=util.find_spec(module)
        if spec is None or not spec.origin:
            raise RuntimeError('Missing build dependency: '+distribution)
        source=Path(spec.origin)
        if spec.submodule_search_locations:
            shutil.copytree(source.parent,root/module,ignore=shutil.ignore_patterns('__pycache__','*.pyc','*.pyd'),dirs_exist_ok=True)
        else:
            shutil.copy2(source,root/source.name)
        dist=metadata.distribution(distribution)
        for file in dist.files or ():
            if '.dist-info/' in str(file).replace('\\','/'):
                target=root/str(file)
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(dist.locate_file(file),target)


if __name__=='__main__':
    vendor(sys.argv[1])
