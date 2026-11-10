"""Verified shadow commit, atomically installed with SQLite's backup API.

OGR edit-group success alone does not prove every insert succeeded. The source
GPKG stays untouched until all staged rows and geometries match the edit buffers.
No native buffers are discarded before installation succeeds.
"""
from pathlib import Path
from uuid import uuid4
import sqlite3,time,gc
from contextlib import closing
from osgeo import ogr

def plain(v):return None if v is None or getattr(v,'isNull',lambda:False)() else v

def rows(layer):
    key='fw_uuid' if layer.fields().indexFromName('fw_uuid')>=0 else 'uuid';result={}
    for f in layer.getFeatures():
        uid=str(f[key])
        if not uid or uid in result:raise ValueError('对象身份缺失或重复：'+layer.name())
        result[uid]=dict(attrs={n:plain(f[n]) for n in layer.fields().names() if n.lower()!='fid'},wkb=bytes(f.geometry().asWkb()))
    return result

def backup(source,target):
    started=time.monotonic()
    def progress(*_):
        if time.monotonic()-started>10:raise RuntimeError('数据库被其他写入占用，保存已取消，编辑仍保留。')
    with closing(sqlite3.connect(str(source),timeout=2)) as src,closing(sqlite3.connect(str(target),timeout=2)) as dst:src.backup(dst,pages=256,progress=progress,sleep=.05)

def install_buffers(workspace):
    canonical=workspace.directory/'engineering.gpkg';stage=canonical.with_name('.save-'+uuid4().hex+'.gpkg');expected={r:rows(l) for r,l in workspace.all_layers.items()};dataset=None
    try:
        backup(canonical,stage)
        dataset=ogr.Open(str(stage),1)
        if dataset is None or dataset.StartTransaction()!=0:raise RuntimeError('无法开启临时库事务。')
        for role,wanted in expected.items():
            active=dataset.GetLayerByName(role)
            if active is None:raise RuntimeError('无法准备保存层：'+role)
            key='fw_uuid' if role in workspace.layers else 'uuid';existing={str(f.GetField(key)):f for f in active}
            for uid,old in existing.items():
                if uid not in wanted and active.DeleteFeature(old.GetFID())!=0:raise RuntimeError('删除写入失败：'+role)
            for uid,row in wanted.items():
                old=existing.get(uid);feature=old.Clone() if old else ogr.Feature(active.GetLayerDefn())
                for n,v in row['attrs'].items():
                    if v is None:feature.SetFieldNull(n)
                    else:feature.SetField(n,v)
                feature.SetGeometry(ogr.CreateGeometryFromWkb(row['wkb']) if row['wkb'] else None)
                result=active.SetFeature(feature) if old else active.CreateFeature(feature)
                if result!=0:raise RuntimeError('临时库写入失败，原工程未变：'+role)
                feature=None
            existing.clear();old=None;active=None
        if dataset.CommitTransaction()!=0:raise RuntimeError('临时库提交失败，原工程未变。')
        dataset=None
        dataset=ogr.Open(str(stage),0)
        for role,wanted in expected.items():
            active=dataset.GetLayerByName(role);key='fw_uuid' if role in workspace.layers else 'uuid';actual={}
            for feature in active:
                geometry=feature.GetGeometryRef();actual[str(feature.GetField(key))]=dict(attrs={name:feature.GetField(name) for name in wanted.get(str(feature.GetField(key)),{}).get('attrs',{})},wkb=bytes(geometry.ExportToWkb(ogr.wkbNDR)) if geometry else b'')
            if actual!=wanted:raise RuntimeError('保存回读不一致，原工程未变：'+role)
            feature=None;geometry=None;active=None
        dataset=None
        backup(stage,canonical)
    finally:
        if dataset is not None:
            try:dataset.RollbackTransaction()
            except Exception:pass
        active=None;dataset=None
        gc.collect()
        if stage.exists():
            assert stage.resolve().parent==workspace.directory.resolve() and stage.name.startswith('.save-')
            try:stage.unlink()
            except PermissionError:pass # a bounded, recoverable staged GPKG; never delete user data
