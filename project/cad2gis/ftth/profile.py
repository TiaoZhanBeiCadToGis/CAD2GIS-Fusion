"""Approved spatial schema and explicit, editable design templates."""
import json
from pathlib import Path

ORDER=('SITE','BOITE','PTECH','IMB','INFRASTRUCTURE','CABLE','ZPM','ZNRO')
GEOMETRY={r:'Point' if r in ORDER[:4] else 'LineString' if r in ('CABLE','INFRASTRUCTURE') else 'MultiPolygon' for r in ORDER}
NAMES=dict(SITE='站点',BOITE='箱盒',PTECH='技术点',IMB='建筑需求',INFRASTRUCTURE='承载设施',CABLE='光缆',ZPM='PM服务区',ZNRO='NRO服务区')
DEVICES={'SITE':('PM','NRO','FDT'),'BOITE':('PBO','BPE','BPI','接头盒'),'PTECH':('手孔','人孔','电杆','墙挂点'),'IMB':('建筑需求',)}
RELATIONS={'CABLE_START':('CABLE',('SITE','BOITE','IMB'),'ORIGINE'),'CABLE_END':('CABLE',('SITE','BOITE','IMB'),'EXTREMITE'),
 'CARRIER_START':('INFRASTRUCTURE',('PTECH',),'ORIGINE'),'CARRIER_END':('INFRASTRUCTURE',('PTECH',),'EXTREMITE'),
 'CABLE_CARRIER':('CABLE',('INFRASTRUCTURE',),'CODE_INFRA'),'BOX_SUPPORT':('BOITE',('PTECH',),'CODE_PTC'),
 'BOX_UPSTREAM':('BOITE',('CABLE',),'CABLE_AMONT'),'BUILDING_SERVICE':('IMB',('BOITE',),'BPE_CODE'),
 'PM':(None,('SITE',),'REF_PM'),'NRO':(None,('SITE',),'REF_NRO'),'AREA':(None,('ZPM','ZNRO'),None),
 'ZONE_PM':('ZPM',('SITE',),'REF_SRO'),'ZONE_NRO':('ZNRO',('SITE',),'REF_NRO')}

def schema():
    return json.loads(Path(__file__).with_name('schema.json').read_text('utf8'))
