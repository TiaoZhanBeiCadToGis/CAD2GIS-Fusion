"""Render the actual candidate geometries; never redraw or beautify their routes."""
from pathlib import Path

import geopandas as gpd
import matplotlib
from matplotlib.lines import Line2D
from shapely import wkb

matplotlib.use('Agg')
import matplotlib.pyplot as plt


def render_comparison(output, package, result):
    output = Path(output)
    plt.rcParams.update({'font.family': 'Microsoft YaHei', 'axes.unicode_minus': False})
    metric = result['working_crs']
    layers = {n: f.to_crs(metric) for n, f in package.layers.items()}
    native = package.layers['IMB'].crs
    def frame(rows):
        return gpd.GeoDataFrame([{'geometry': wkb.loads(r['geometry_wkb'], hex=True)} for r in rows],
                                columns=['geometry'], geometry='geometry', crs=native).to_crs(metric)
    before, after = frame(result['baseline']), frame(result['assignments'])
    feeders, devices = frame(result['feeders']), frame(result['devices'])
    display_ids = {d['device_id']: f'N{i:02}' for i, d in enumerate(result['devices'], 1)}
    b = layers['IMB'].total_bounds
    bounds = (b[0] - 70, b[1] - 70, b[2] + 70, b[3] + 70)
    metrics = result['metrics']

    def draw(ax, shared, box, detail=False):
        if not layers['INFRASTRUCTURE'].empty:
            layers['INFRASTRUCTURE'].plot(ax=ax, color='#c4cdd2', linewidth=.7, zorder=1)
        if not layers['CABLE'].empty:
            layers['CABLE'].plot(ax=ax, color='#526e7c', linewidth=.8, zorder=2)
        (after if shared else before).plot(ax=ax, color='#268b86' if shared else '#9b5ba5',
            linewidth=1.05 if detail else .65, alpha=.85, zorder=3)
        if shared and not feeders.empty:
            feeders.plot(ax=ax, color='#c06a23', linewidth=2 if detail else 1.3, zorder=4)
        layers['IMB'].plot(ax=ax, color='#3c74ae', markersize=22 if detail else 8,
            edgecolor='white', linewidth=.3, zorder=5)
        layers['BOITE'].plot(ax=ax, color='#263d4d', marker='s', markersize=26 if detail else 14, zorder=6)
        layers['SITE'].plot(ax=ax, color='#bc2d4e', marker='*', markersize=140 if detail else 65, zorder=7)
        if shared and not devices.empty:
            devices.plot(ax=ax, color='#e88c20', marker='^', markersize=70 if detail else 30,
                         edgecolor='white', linewidth=.5, zorder=8)
        ax.set_xlim(box[0], box[2]); ax.set_ylim(box[1], box[3])
        ax.set_aspect('equal'); ax.axis('off')
        length = 100 if box[2] - box[0] < 1000 else 500
        x, y = box[0] + .04 * (box[2] - box[0]), box[1] + .04 * (box[3] - box[1])
        ax.plot([x, x + length], [y, y], color='#496577', linewidth=2)
        ax.text(x + length / 2, y + .02 * (box[3] - box[1]), f'{length} m', ha='center', fontsize=9)
        if detail:
            for i, d in enumerate(result['devices']):
                point = devices.geometry.iloc[i]
                if shared and box[0] < point.x < box[2] and box[1] < point.y < box[3]:
                    ax.annotate(f"{display_ids[d['device_id']]} · {d['load']}/{d['capacity']}",
                        point.coords[0], xytext=(7, 9), textcoords='offset points', fontsize=10,
                        color='#8b4d12', bbox={'facecolor': 'white', 'edgecolor': 'none', 'alpha': .8}, zorder=10)

    legend = [Line2D([], [], color='#9b5ba5', label='原设备方案：逐户候选线'),
              Line2D([], [], color='#268b86', label='增设方案：逐户候选线'),
              Line2D([], [], color='#c06a23', linewidth=2, label='新增共享馈线候选'),
              Line2D([], [], marker='^', color='#e88c20', linestyle='', label='新增盒体候选'),
              Line2D([], [], marker='s', color='#263d4d', linestyle='', label='保留的原 FAT'),
              Line2D([], [], marker='o', color='#3c74ae', linestyle='', label='IMB：位置不变')]

    def save_pair(box, name, detail=False):
        fig, axes = plt.subplots(1, 2, figsize=(20, 12), facecolor='white')
        fig.subplots_adjust(left=.035, right=.98, top=.80, bottom=.18, wspace=.05)
        for ax, shared in zip(axes, (False, True), strict=True):
            draw(ax, shared, box, detail)
        axes[0].set_title('保留原设备｜逐户补全基准', fontsize=15, pad=12)
        axes[1].set_title('局部共享接入｜标签：分配 IMB 数 / 研究容量' if detail else
            f"增设共享盒体｜{metrics['new_device_count']} 盒 / {metrics['new_device_support_count']} 处，服务 {metrics['shared_imbs']} 点", fontsize=15, pad=12)
        fig.suptitle('印尼新增 PBO/FAT 共享接入：系统实际连线对比' + ('（局部）' if detail else '（全区）'),
                     fontsize=23, color='#214353', y=.96, weight='bold')
        fig.text(.04, .905, f"同一批 {metrics['requested_units']} 点基线｜原设备全部保留｜候选覆盖 {metrics['baseline_candidates']} → {metrics['shared_candidates']} 点｜新盒体类型和工程条件待确认", fontsize=12, color='#506f7e')
        fig.text(.04, .872, f"全区接入候选光缆合计：{metrics['baseline_access_m']/1000:.2f} km → {metrics['shared_total_cable_m']/1000:.2f} km（含新增馈线 {metrics['new_feeder_m']/1000:.2f} km；相同原主干未计入）", fontsize=12, color='#506f7e')
        fig.legend(handles=legend, loc='lower left', bbox_to_anchor=(.035, .07), ncol=3,
                   frameon=False, fontsize=11, columnspacing=3, labelspacing=1.2)
        fig.text(.04, .045, '长度为各条候选光缆几何之和，不是开挖长度、纤芯米数或报价。新增设备为4/8/16服务单位研究规格。', fontsize=10, color='#627985')
        fig.text(.04, .022, '最后杆到建筑的跨段保持原证据；端口、分光/接续功能、馈线芯数、安装与跨越许可、光学预算均待确认。', fontsize=10, color='#627985')
        fig.savefig(output / (name + '.png'), dpi=200, facecolor='white')
        fig.savefig(output / (name + '.pdf'), facecolor='white')
        plt.close(fig)

    save_pair(bounds, '印尼_原设备与新增共享盒体_全区实际连线对比')
    if result['devices']:
        baseline_by_imb = {a['premise']: a for a in result['baseline']}
        def saving(d):
            assigned = [a for a in result['assignments'] if a['site_id'] == d['device_id']]
            feeder = next(f for f in result['feeders'] if f['device_id'] == d['device_id'])
            return sum(baseline_by_imb[a['premise']]['length_m'] - a['length_m'] for a in assigned) - feeder['length_m']
        chosen = sorted(result['devices'], key=lambda d: (-saving(d), d['device_id']))[:2]
        for i, device in enumerate(chosen, 1):
            parent = device['original_parent']
            selected = [a for a in result['assignments'] if a['original_parent'] == parent]
            extent = frame(selected + [f for f in result['feeders'] if f['original_parent'] == parent]).total_bounds
            box = (extent[0] - 45, extent[1] - 45, extent[2] + 45, extent[3] + 45)
            save_pair(box, f'印尼_共享接入_局部{i}_实际连线对比', detail=True)
