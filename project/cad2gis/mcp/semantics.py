"""Expose the shared vocabulary as suggestions without accepting source facts."""
from cad2gis.config import AppConfig
from cad2gis.exceptions import ConfigError

from .contracts import ToolError


def match_terms(terms, source_field):
    try:
        registry = AppConfig().load().semantic_normalization_registry
    except ConfigError as exc:
        raise ToolError('CONFIGURATION_INVALID', str(exc)) from exc
    return dict(
        registry_version=registry.registry_version,
        status='REVIEW_REQUIRED',
        source_verified=False,
        formal_output_modified=False,
        items=[dict(raw_value=term, source_field=source_field,
                    candidates=[candidate.to_dict()
                                for candidate in registry.match(term, source_field)])
               for term in terms],
        limitations=[
            'Exact vocabulary matches are candidates, not accepted classifications.',
            'Caller-supplied text is not verified CAD evidence; geometry and scope gates still apply.',
            'Alias confidence does not measure business classification accuracy.',
        ])
