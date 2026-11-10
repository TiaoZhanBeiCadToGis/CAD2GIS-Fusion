"""Plot saved candidate geometry over the downloaded road/building context."""
from pathlib import Path

import geopandas as gpd
import matplotlib
from matplotlib.lines import Line2D
from shapely import wkb

matplotlib.use('Agg')
import matplotlib.pyplot as plt


def render_three_scenarios(output, package, result, context_gpkg):
    output = Path(output)
    crs, native = result['working_crs'], package.layers['IMB'].crs
    plt.rcParams.update({'font.family': 'Microsoft YaHei', 'axes.unicode_minus': False})
    def frame(rows):
        return gpd.GeoDataFrame({'geometry': [wkb.loads(r['geometry_wkb'], hex=True) for r in rows]},
                               geometry='geometry', crs=native).to_crs(crs)
    source = {k: f.to_crs(crs) for k, f in package.layers.items()}
    roads = gpd.read_file(context_gpkg, layer='road_centerlines').to_crs(crs)
    buildings = gpd.read_file(context_gpkg, layer='building_footprints').to_crs(crs)
    data = {k: {name: frame(result[k].get(name, [])) for name in ('assignments', 'devices', 'feeders', 'new_supports', 'new_branches')}
            for k in ('baseline', 'online', 'expanded')}
    titles = {'baseline': 'A 保留原设备｜逐户补全', 'online': 'B 原线上增设｜上一轮方案',
              'expanded': 'C 允许原线外新建｜设备＋支撑＋支路'}
    palette = {'baseline': '#9874aa', 'online': '#31938d', 'expanded': '#1c8c91'}
    ids = {d['device_id']: f'E{i:02}' for i, d in enumerate(result['expanded']['devices'], 1)}
    def plot(ax, key, extent, detail):
        for f, options in [(buildings, {'facecolor': '#e7ebef', 'edgecolor': '#cbd2d7', 'linewidth': .35}),
                           (roads, {'color': '#bcc5cc', 'linewidth': .65}),
                           (source['CABLE'], {'color': '#667d86', 'linewidth': .65})]:
            if not f.empty:
                f.plot(ax=ax, **options, zorder=1)
        d = data[key]
        if not d['assignments'].empty:
            d['assignments'].plot(ax=ax, color=palette[key], linewidth=.95 if detail else .55, alpha=.85, zorder=3)
        if not d['new_branches'].empty:
            d['new_branches'].plot(ax=ax, color='#ed8544', linewidth=2.2 if detail else 1.1, alpha=.85, zorder=4)
        if not d['feeders'].empty:
            d['feeders'].plot(ax=ax, color='#a95b21', linewidth=1.2 if detail else .8, zorder=5)
        source['IMB'].plot(ax=ax, color='#366caa', markersize=17 if detail else 5, zorder=6)
        source['BOITE'].plot(ax=ax, color='#263d4d', marker='s', markersize=21 if detail else 10, zorder=7)
        source['SITE'].plot(ax=ax, color='#bb294c', marker='*', markersize=100 if detail else 45, zorder=8)
        if not d['new_supports'].empty:
            d['new_supports'].plot(ax=ax, facecolor='white', edgecolor='#df6f24', marker='o',
                                   markersize=12 if detail else 3, linewidth=.5, zorder=8)
        for i, device in enumerate(result[key]['devices']):
            point = d['devices'].geometry.iloc[i]
            offline = device['placement'] == 'OFF_ORIGINAL_ROUTE'
            ax.scatter([point.x], [point.y], marker='D' if offline else '^',
                       color='#d34824' if offline else '#d99a23', s=(47 if detail else 18),
                       edgecolor='white', linewidth=.4, zorder=10)
            if detail and extent[0] < point.x < extent[2] and extent[1] < point.y < extent[3]:
                label = ids.get(device['device_id'], '原线盒')
                ax.annotate(f"{label} {device['load']}/{device['capacity']}", point.coords[0], xytext=(5, 6),
                            textcoords='offset points', fontsize=8, color='#9a4227', zorder=11,
                            bbox={'facecolor': 'white', 'edgecolor': 'none', 'alpha': .8})
        ax.set_xlim(extent[0], extent[2]); ax.set_ylim(extent[1], extent[3])
        ax.set_aspect('equal'); ax.axis('off')
        m = result[key]['metrics']
        ax.set_title(titles[key] + f"\n{m['coverage']}点｜新增盒{m['new_boxes']}（原线外{m['off_original_boxes']}）\n接入光缆{m['total_cable_m']/1000:.2f}km｜研究分{m['research_score']:.0f}",
                     fontsize=11 if detail else 12, pad=10)
        length = 100 if extent[2] - extent[0] < 1200 else 500
        x, y = extent[0] + .04*(extent[2]-extent[0]), extent[1] + .03*(extent[3]-extent[1])
        ax.plot([x, x+length], [y, y], color='#4d6776', linewidth=2)
        ax.text(x+length/2, y+.025*(extent[3]-extent[1]), f'{length}m', ha='center', fontsize=8)
    legend = [Line2D([], [], color='#bcc5cc', label='OSM道路／浅灰建筑'),
              Line2D([], [], color='#1c8c91', label='逐户接入候选（各方案颜色不同）'),
              Line2D([], [], color='#a95b21', label='新增共享馈线'),
              Line2D([], [], color='#ed8544', linewidth=3, label='新建承载支路候选'),
              Line2D([], [], color='#263d4d', marker='s', linestyle='', label='原FAT（保留）'),
              Line2D([], [], color='#d99a23', marker='^', linestyle='', label='原线上新增盒体'),
              Line2D([], [], color='#d34824', marker='D', linestyle='', label='原线外新增盒体'),
              Line2D([], [], color='#df6f24', marker='o', markerfacecolor='white', linestyle='', label='新支撑（类型待核）')]
    def save(extent, name, detail=False):
        fig, axes = plt.subplots(1, 3, figsize=(25, 13), facecolor='white')
        fig.subplots_adjust(left=.025, right=.985, top=.79, bottom=.19, wspace=.04)
        for ax, key in zip(axes, ('baseline', 'online', 'expanded'), strict=True):
            plot(ax, key, extent, detail)
        fig.suptitle('印尼原线外联合选址：三套方案的实际连线' + ('（局部）' if detail else '（全区）'),
                     fontsize=23, y=.97, color='#214353', weight='bold')
        fig.text(.035, .92, '同一批682点研究需求与原设备｜新增位置由道路/需求生成；不是已有设备或已批准施工位置', fontsize=12, color='#526e7c')
        fig.text(.035, .885, '三方案按同一研究规则重新计量；标题指标均为全区值。B保留上一轮决策，C在有限候选和原FAT父域内求解。', fontsize=11, color='#526e7c')
        fig.legend(handles=legend, loc='lower left', bbox_to_anchor=(.03, .07), ncol=4, frameon=False, fontsize=10)
        fig.text(.035, .045, '道路中心线仅为研究走廊；路宽、路侧、杆/井类型、土地/跨越许可、端口、馈线芯数和光学预算待确认。', fontsize=10, color='#667d89')
        fig.text(.035, .022, '© OpenStreetMap contributors · ODbL 1.0 · 既有2026-10-20下载快照；光缆路径和研究分不是开挖量、纤芯米或报价。', fontsize=10, color='#667d89')
        for extension in ('png', 'pdf'):
            fig.savefig(output/(name+'.'+extension), dpi=180, facecolor='white')
        plt.close(fig)
    extent = source['IMB'].total_bounds
    bounds = (extent[0]-65, extent[1]-65, extent[2]+65, extent[3]+65)
    save(bounds, '印尼_三方案_全区实际连线对比')
    off = [d for d in result['expanded']['devices'] if d['placement'] == 'OFF_ORIGINAL_ROUTE']
    chosen, parents = [], set()
    for d in sorted(off, key=lambda d: (-d['load'] * d['distance_to_original_m'], d['device_id'])):
        if d['original_parent'] not in parents:
            chosen.append(d); parents.add(d['original_parent'])
        if len(chosen) == 2:
            break
    for i, d in enumerate(chosen, 1):
        rows = [a for a in result['expanded']['assignments'] if a['original_parent'] == d['original_parent']]
        rows += [f for f in result['expanded']['feeders'] if f['original_parent'] == d['original_parent']]
        b = frame(rows).total_bounds
        save((b[0]-35, b[1]-35, b[2]+35, b[3]+35), f'印尼_原线外联合选址_局部{i}_实际连线对比', True)
    for key in ('baseline', 'online', 'expanded'):
        fig, ax = plt.subplots(figsize=(13, 12), facecolor='white')
        fig.subplots_adjust(left=.025, right=.98, bottom=.10, top=.88)
        plot(ax, key, bounds, False)
        fig.text(.035, .035, '待审核候选；安装/施工/光学条件未确认。© OpenStreetMap contributors · ODbL 1.0', fontsize=10)
        fig.savefig(output/f'印尼_{key}_全区实际连线.png', dpi=180, facecolor='white')
        plt.close(fig)
