"""Qt-free read-only UI session over the frozen G0 CommandProvider protocol."""
from copy import deepcopy
from uuid import uuid4

from cad2gis.commands import CommandRequest
from cad2gis.commands.assets import validate_result
from cad2gis.commands.models import ObjectRef


class ReadOnlySession:
    """Owns a view snapshot, not a domain transaction or Agent permission policy.

    Agent workers receive JSON from snapshot(). Only the host calls locate() on
    return. The view token protects close/reopen, clear and selection races which
    need not change the engineering revision. All mutations here are UI state.
    """

    def __init__(self, provider, *, page_size=100):
        if not 1 <= page_size <= 100:
            raise ValueError('page_size must be in 1..100')
        self.provider = provider
        self.page_size = page_size
        self.invalidate()

    def invalidate(self):
        self.view_id = str(uuid4())
        self.selection_generation = 0
        self.context = None
        self.objects = []
        self.issues = []
        self.selected = []
        self.readiness = {}
        self._index = {}

    def _check_context(self):
        if self.context is None:
            raise ValueError('工程上下文已失效，请重新加载场景。')
        live = self.provider.context().model_copy(update={'selection': []})
        base = self.context.model_copy(update={'selection': []})
        if live != base:
            self.invalidate()
            raise ValueError('工程上下文已变化，请重新加载场景。')

    def _read(self, command, **parameters):
        self._check_context()
        request = CommandRequest(request_id=uuid4(), command_id=command,
            actor_id='qgis-local-designer', channel='QGIS', context=self.context,
            parameters=parameters)
        result = self.provider.request(request)
        validate_result(result)
        if result.request_id != request.request_id or result.command_id != command:
            raise ValueError('命令响应与请求不匹配。')
        self._check_context()
        if result.status != 'SUCCEEDED':
            code = result.error.code if result.error else result.status
            raise ValueError(f'读取失败：{code}')
        return result

    def _pages(self, command):
        items, offset = [], 0
        while True:
            result = self._read(command, offset=offset, limit=self.page_size)
            items.extend(result.data['items'])
            if result.page is None:
                raise ValueError('分页响应缺少页信息。')
            next_offset = result.page.next_offset
            if next_offset is None:
                return items
            if next_offset <= offset:
                raise ValueError('分页响应没有前进。')
            offset = next_offset

    def refresh(self):
        self.invalidate()
        self.context = self.provider.context().model_copy(deep=True, update={'selection': []})
        try:
            readiness = self._read('project.check_readiness').data
            objects = self._pages('selection.inspect')
            issues = self._pages('gap.list')
            index = {item['fw_uuid']: item for item in objects}
            if len(index) != len(objects):
                raise ValueError('对象 UUID 不唯一。')
        except Exception:
            self.invalidate()
            raise
        self.readiness, self.objects, self.issues = readiness, objects, issues
        self._index = index

    def select(self, uuids):
        self._check_context()
        ids = list(dict.fromkeys(str(value) for value in uuids))
        if any(value not in self._index for value in ids):
            raise ValueError('未知对象：不能按 CODE 或 feature id 猜测定位。')
        if not ids:
            self.clear()
            return
        refs = [ObjectRef(fw_uuid=value, object_type=self._index[value]['object_type']) for value in ids]
        previous = self.context
        self.context = self.context.model_copy(update={'selection': refs})
        try:
            selected = self._pages('selection.inspect')
            if {item['fw_uuid'] for item in selected} != set(ids):
                raise ValueError('对象响应与当前选择不一致。')
        except Exception:
            if self.context is not None:
                self.context = previous
            raise
        self.selected = selected
        self.selection_generation += 1

    def clear(self):
        if self.context is not None:
            self.context = self.context.model_copy(update={'selection': []})
        self.selected = []
        self.selection_generation += 1

    def context_record(self):
        self._check_context()
        return self.context.to_record()

    def snapshot(self):
        return {'context': self.context_record(), 'view_id': self.view_id,
                'selection_generation': self.selection_generation}

    def locate(self, snapshot, uuids):
        """Reject stale results without moving the current selection."""
        try:
            if not isinstance(snapshot, dict) or snapshot != self.snapshot():
                return False
            self.select(uuids)
            return True
        except (ValueError, TypeError):
            return False

    def object_record(self, object_uuid):
        self._check_context()
        value = self._index.get(str(object_uuid))
        return deepcopy(value) if value is not None else None
