"""Small explicit Agent capability surface; never exposes arbitrary code."""
from copy import deepcopy


def _string(description):
    return {'type': 'string', 'description': description}


LAYER = _string('图层 ID 或唯一名称。先用get_context确认；同角色来源/工作副本优先工作层，只在仍有歧义时询问。')
POINT = {'type': 'array', 'items': {'type': 'number'}, 'minItems': 2, 'maxItems': 2,
         'description': '显式端点 XY 坐标必须使用指定道路图层的 CRS（先读取该图层 CRS）；不是地图工程 CRS。未提供时自动转换当前选中的两个点，勿猜坐标。'}
TOOLS = [
    ('get_context', '读取当前工程、CRS、图层列表和选择状态。每次新请求先读取，不猜当前选择。', {}, []),
    ('inspect_selection', '读取真实选中对象、属性、源 HANDLE、原 CRS 坐标与经纬度；原图证据不等于现场测量。', {'layer_id': LAYER}, []),
    ('query_features', '按编号/名称/字段查找对象，或统计整层/八大业务层的真实数量及完整经纬度范围。无需先手动选择。默认优先工作层，避免来源副本重复计数；bounds_wgs84涵盖全部匹配几何，features仅是分页。select=true可定位匹配对象。',
     {'layer_id': LAYER, 'role': {'type': 'string', 'enum': ['SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO']},
      'field': _string('明确字段名称；不指定仅搜索业务CODE、名称与显示标签。查HANDLE或fw_uuid须显式指定field，避免数字片段误匹配。'),
      'value': _string('要查找的值；省略为全量统计。'),
      'match': {'type':'string','enum':['exact','contains']},
      'offset': {'type':'integer','minimum':0}, 'limit': {'type':'integer','minimum':1,'maximum':10},
      'select': {'type':'boolean','description':'只改变地图选择和视图，不修改属性/几何。默认false。定位明确编号应使用exact；模糊候选先不选中，核验身份后精确定位。'}}, []),
    ('layer_summary', '统计当前八大业务图层的实际数量、字段与缺值。有工作层时优先工作层，不重复计入来源副本；也可指定单层。', {'layer_id': LAYER}, []),
    ('measure_selection', '使用真实几何计算当前选择的长度、面积或两个点间实际距离，以米/平方米返回方法。', {'layer_id': LAYER}, []),
    ('prepare_move', '预览将选中图元平移多少米。dx_m正东负西，dy_m正北负南，必须有用户明确位移。只生成提案，等待用户在界面批准。',
     {'layer_id': LAYER, 'dx_m': {'type': 'number'}, 'dy_m': {'type': 'number'}}, ['dx_m', 'dy_m']),
    ('cancel_edit_proposals', '用户明确取消/放弃尚未批准的方案时调用。取消待批准提案但不撤销已批准修改；已批准修改应使用undo。普通追问不取消提案。', {}, []),
    ('undo', '撤销指定或最近一次本 Agent 修改；遇到其他人后续编辑拒绝，绝不撤销来源层。', {'undo_id': _string('本 Agent 回执的 undo_id；省略为最近一次。')}, []),
    ('shortest_path', '沿指定 highway 道路计算当前2个选中点间最短路径、米制路长、吸附偏移，生成可清理的临时路径层。默认双向；存在方向字段须按其值处理，断路不返回直线冒充路径。',
     {'road_layer_id': LAYER, 'start': POINT, 'end': POINT, 'max_snap_m': {'type': 'number', 'minimum': 0, 'maximum': 1000}}, []),
    ('flash_result', '按路径顺序在地图高亮/闪烁本 Agent 生成的临时路径。',
     {'result_id': _string('工具回执中的 result_id'), 'interval_ms': {'type': 'integer', 'minimum': 100, 'maximum': 2000}}, ['result_id']),
    ('remove_result', '只移除本 Agent 拥有的临时结果层，不删源文件、不删除其他图层。', {'result_id': _string('回执的 result_id')}, ['result_id']),
    ('reproject_layer', '真实转换图层坐标并生成临时结果层。目标 CRS 未给时向用户询问，不能自行猜测；绝非仅更换CRS标签。',
     {'layer_id': LAYER, 'target_crs': _string('用户明确指定的目标 CRS，如 EPSG:32651。缺省时需要向用户询问。')}, ['layer_id']),
    ('infrastructure_connectivity', '仅以 INFRASTRUCTURE 为物理边、PTECH 为节点检查连通分量、孤立节点、端点引用及几何冲突。不能把 BOITE/IMB 冒充 PTECH。',
     {'tolerance_m': {'type': 'number', 'minimum': 0, 'maximum': 10}}, []),
    ('coverage', '分别检查候选服务关联、空间服务区、逻辑可达和容量证据。总容量大于总需求不代表逐设备覆盖。未确认需求或容量单位时结果未知。',
     {'capacity_unit': {'type': 'string', 'enum': ['premises'], 'description': '仅在用户明确确认BOITE.CAPACITE以用户接入数计时提供。光纤数、熔纤盘数不属于此单位。'}}, []),
    ('reuse_summary', '按明确状态证据统计利旧资产、分母与去重长度。缺证据单列未知，不能把未知归成新建。', {}, []),
    ('service_relations', '显示IMB到其唯一BPE_CODE服务箱的临时候选关系线，便于核对分配；这些线不是施工入户路由。', {}, []),
    ('prepare_review_workspace', '用户已要求审查/设计当前转换工程且尚无工作层时，准备独立工程副本供审查。只复制来源，不修改业务属性/几何；已有工作层直接复用。返回新工程保存位置。不得用于普通聊天。', {}, []),
    ('review_plan', '对当前工程工作层执行确定性设计校核，按阻断、缺资料、未验证规则给出复核步骤。返回真实对象身份、指纹和action_id，不改数据、不批准。若返回working_layers缺口，用prepare_review_workspace准备独立副本后继续。',
     {'offset': {'type': 'integer', 'minimum': 0}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 20}}, []),
    ('locate_review_action', '在地图选择并定位最近review_plan中某组问题的全部受影响对象。工程指纹改变即拒绝，须重新校核。只改变选择和视图。',
     {'action_id': _string('review_plan返回的action_id'), 'input_fingerprint': _string('review_plan.binding.input_fingerprint')},
     ['action_id', 'input_fingerprint']),
    ('source_evidence', '按当前对象明确的来源HANDLE回放经SHA256核验的原图DXF及块/布局证据，生成本地SVG/HTML。原图内容不是现场测量。缺省使用唯一选中工作对象。',
     {'object_id': _string('工作对象fw_uuid'), 'layout_name': _string('Model或明确的图纸布局名'), 'render': {'type':'boolean'}}, []),
    ('length_evidence', '读取选中线对象的标注长度、原图几何长度、当前GIS和测地长度；保留重合路径、显示倍率、文本覆盖及分段歧义，不改业务长度。',
     {'object_id': _string('工作对象fw_uuid')}, []),
    ('explain_review_issue', '按原图解释问题并列补证清单：缺CODE的IMB逐对象核对名称/锚点/候选编号，禁止用名称数字新编CODE；TOP-004核对原图点与边界；四类未验证规则返回已有线索、已核范围及仍缺资料，线索不等于通过。',
     {'object_id': _string('IMB工作对象fw_uuid；全局未验证规则无需对象'),
      'rule_id': {'type':'string','enum':['TOP-004','MISSING_BUSINESS_CODE','FW-A-CAD_FIDELITY',
          'FW-A-OPTICAL_BUDGET','FW-A-COMMON_RISK','FW-A-POWER_CLEARANCE']}}, []),
    ('prepare_boundary_revision', '仅对已证实的原图FAT小区超出大边界冲突，预览将小区纳入关联ZPM及ZNRO的独立设计场景。需用户点击批准，不能移动用户点或按距离改归属；不是实测/施工批准。',
     {'object_id': _string('解释工具返回的IMB UUID'), 'input_fingerprint': _string('解释工具返回的当前工作指纹')}, ['object_id','input_fingerprint']),
    ('calibration_status', '读取用户在原图证据与校准面板导入的控制点报告；没有控制点保持待校准，禁止从底图或历史偏移伪造测量。', {}, []),
    ('prepare_calibration', '对用户已导入且通过独立检查点/容差/范围检查的校准报告，预览全部工作层的独立校准场景；超出控制点包围范围拒绝。须用户点击批准。',
     {'calibration_id': _string('calibration_status返回的report_sha256')}, ['calibration_id']),
]


def tool_schemas():
    return [{'type': 'function', 'function': {'name': name, 'description': desc,
        'parameters': {'type': 'object', 'properties': deepcopy(props), 'required': required,
                       'additionalProperties': False}}} for name, desc, props, required in TOOLS]
