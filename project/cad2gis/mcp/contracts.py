"""Strict public inputs and transport-independent errors for the local adapter."""
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ToolError(RuntimeError):
    def __init__(self, code: str, message: str = '', retryable: bool = False,
                 required_information: list[str] | None = None):
        super().__init__(message or code)
        self.code = code
        self.retryable = retryable
        self.required_information = required_information or []

    def record(self) -> dict:
        return dict(code=self.code, message=str(self), retryable=self.retryable,
                    required_information=self.required_information)


def envelope(data: Any = None, error: ToolError | None = None, job_id: str | None = None) -> dict:
    record = dict(contract_version='1.0', ok=error is None, data=data,
                  error=error.record() if error else None)
    if job_id is not None:
        record['job_id'] = job_id
    return record


class Arguments(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)


class CapabilitiesArguments(Arguments):
    pass


class MatchTermsArguments(Arguments):
    terms: list[Annotated[str, Field(min_length=1, max_length=512)]] = Field(
        min_length=1, max_length=32)
    source_field: str = Field(
        default='text_content', max_length=128,
        pattern=r'^(text|text_content|layer|block_name|block_attrs(?::.+)?)$')


class InspectArguments(Arguments):
    input_path: str = Field(min_length=1)
    request_key: str | None = Field(default=None, min_length=1, max_length=128)


class ConvertArguments(InspectArguments):
    output_format: Literal['gpkg', 'shapefile', 'geojson'] = 'gpkg'
    delivery: Literal['gis', 'qgis_project'] = 'gis'
    source_epsg: int | None = Field(default=None, gt=0)
    target_epsg: int | None = Field(default=None, gt=0)
    profile_id: str = Field(default='auto', min_length=1)

    @model_validator(mode='after')
    def qgis_requires_gpkg(self):
        if self.delivery == 'qgis_project' and self.output_format != 'gpkg':
            raise ValueError('qgis_project delivery requires gpkg')
        return self


class JobArguments(Arguments):
    job_id: str
    after_event: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=200)


class CancelArguments(Arguments):
    job_id: str


class ReadArguments(Arguments):
    job_id: str
    artifact_id: str
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=16384, ge=4, le=65536)


class ReviewArguments(Arguments):
    conversion_job_id: str
    review_profile_id: Literal['eight_layer', 'morocco', 'indonesia'] | None = None
    request_key: str | None = Field(default=None, min_length=1, max_length=128)


class FindingArguments(Arguments):
    review_job_id: str
    status: Literal['PASS', 'FAIL', 'NOT_APPLICABLE', 'UNVERIFIABLE', 'ERROR'] | None = None
    severity: Literal['INFO', 'WARNING', 'ERROR', 'CRITICAL'] | None = None
    rule_id: str | None = None
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)


class ReviewPlanArguments(Arguments):
    review_job_id: str
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=100)


class FeatureArguments(Arguments):
    conversion_job_id: str
    layer: Literal['SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO']
    code: str | None = None
    handle: str | None = None
    feature_id: int | None = Field(default=None, ge=0)

    @model_validator(mode='after')
    def one_selector(self):
        if sum(value is not None for value in (self.code, self.handle, self.feature_id)) != 1:
            raise ValueError('Specify exactly one of code, handle, feature_id')
        return self


class SourceEvidenceArguments(FeatureArguments):
    kind: Literal['source', 'dimensions', 'lengths'] = 'source'
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=10, ge=1, le=20)
