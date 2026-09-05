import sqlite3
import struct

from shapely.geometry import Point
from cad2gis.reverse_geocoding import LookupResult


def make_gpkg(path, srs=4326):
    c = sqlite3.connect(path)
    c.executescript('CREATE TABLE gpkg_geometry_columns(table_name,column_name,srs_id);'
                    'CREATE TABLE BOITE(fid INTEGER PRIMARY KEY, geom BLOB, ADRESSSE TEXT, CODE_POSTAL TEXT, VILLE TEXT);')
    c.execute('INSERT INTO gpkg_geometry_columns VALUES (?,?,?)', ('BOITE', 'geom', srs))
    blob = b'GP' + bytes([0, 1]) + struct.pack('<i', srs) + Point(122.9, .6).wkb
    c.execute('INSERT INTO BOITE VALUES(?,?,?,?,?)', (7, blob, 'Manual address', None, None))
    c.commit(); c.close()


class Fake:
    def lookup(self, lat, lon, **kwargs):
        assert kwargs['for_export']
        return LookupResult(lat, lon, 'OK', provider='OSM', postcode='96218', country_code='ID',
                            address='OSM coarse address', export_allowed=True)


def test_batch_copy_preserves_original_geometry_and_existing_address(tmp_path):
    from cad2gis.address_batch import enrich_gpkg
    src, dst = tmp_path/'in.gpkg', tmp_path/'out.gpkg'
    make_gpkg(src)
    report = enrich_gpkg(src, Fake(), output=dst, write=True, country='ID')
    assert report['fields_written'] == 1
    with sqlite3.connect(src) as c:
        before = c.execute('SELECT geom,ADRESSSE,CODE_POSTAL FROM BOITE').fetchone()
    with sqlite3.connect(dst) as c:
        after = c.execute('SELECT geom,ADRESSSE,CODE_POSTAL FROM BOITE').fetchone()
    assert before[2] is None and after[2] == '96218'
    assert before[:2] == after[:2]


def test_dry_run_and_unknown_crs_do_not_modify_or_query(tmp_path):
    from cad2gis.address_batch import enrich_gpkg
    src = tmp_path/'in.gpkg'
    make_gpkg(src, srs=0)
    class Never:
        def lookup(self, *a, **kw):
            raise AssertionError('Unknown CRS must not be queried')
    report = enrich_gpkg(src, Never())
    assert report['results'][0]['status'] == 'UNKNOWN_CRS'
    assert report['fields_written'] == 0


def test_google_or_country_mismatch_result_never_persisted(tmp_path):
    from cad2gis.address_batch import enrich_gpkg
    src, dst = tmp_path/'in.gpkg', tmp_path/'out.gpkg'
    make_gpkg(src)
    class Google:
        def lookup(self,*a, **kw):
            return LookupResult(.6,122.9,'OK',provider='GOOGLE',postcode='96218',country_code='ID')
    r = enrich_gpkg(src,Google(),output=dst,write=True,country='ID')
    assert r['fields_written'] == 0
    assert r['results'][0]['status'] == 'EXPORT_NOT_ALLOWED'


def test_offline_batch_reports_disabled_not_license_failure(tmp_path):
    from cad2gis.address_batch import enrich_gpkg
    from cad2gis.reverse_geocoding import ReverseGeocoder
    src = tmp_path/'in.gpkg'
    make_gpkg(src)
    result = enrich_gpkg(src, ReverseGeocoder(), country='ID')
    assert result['results'][0]['status'] == 'DISABLED'
