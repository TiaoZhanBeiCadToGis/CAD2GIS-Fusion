"""Explicit metric projection for one design worker or asynchronous task.

The legacy default is retained for preset projects. Set the project projection
at the worker boundary; geometry/source CRS arguments retain their own meaning.
No process-wide Transformer or projection behavior is patched.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import math

from pyproj import CRS
from pyproj.exceptions import CRSError

_metric_crs = ContextVar('cad2gis_design_metric_crs', default='EPSG:32629')


def metric_crs():
    """Return this worker's normalized projected CRS string."""
    return _metric_crs.get()


def set_metric_crs(value):
    """Validate and set metre-based projected CRS; return its ContextVar token.

    Rejected inputs do not change the current context. Both horizontal axes
    must be in metres, preventing geographic degrees or projected feet from
    being interpreted as engineering metre distances.
    """
    try:
        crs = CRS.from_user_input(value)
    except (CRSError, TypeError, ValueError) as exc:
        raise ValueError('DESIGN_METRIC_CRS_INVALID') from exc
    axes = crs.axis_info
    if (not crs.is_projected or len(axes) < 2 or
            any(not math.isfinite(axis.unit_conversion_factor) or
                abs(axis.unit_conversion_factor - 1.) > 1e-9 for axis in axes)):
        raise ValueError('DESIGN_METRIC_CRS_REQUIRES_PROJECTED_METRES')
    return _metric_crs.set(crs.to_string())


@contextmanager
def using_metric_crs(value):
    """Temporarily use project metres, restoring nested state even on failure."""
    token = set_metric_crs(value)
    try:
        yield metric_crs()
    finally:
        _metric_crs.reset(token)
