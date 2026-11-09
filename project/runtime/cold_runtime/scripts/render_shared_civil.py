"""Maps of actual projected coordinates; thickness denotes cable count in one duct."""
import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from shapely.geometry import box


def render_comparison(output, result, graph, root, terminals, buildings, roads):
    plt.rcParams.update({'font.family': 'Microsoft YaHei', 'axes.unicode_minus': False})
    points = [root, *terminals.values()]
    x0, x1 = min(p.x for p in points)-18, max(p.x for p in points)+18
    y0, y1 = min(p.y for p in points)-18, max(p.y for p in points)+18
    extent = box(x0, y0, x1, y1)
    buildings = buildings[buildings.intersects(extent)]
    roads = roads[roads.intersects(extent)]
    titles = {'original_c': '原 C：逐条直连接入', 'shortest': '同一候选图：各户最短路',
              'civil_only': '共享树：只优化管道长度', 'joint': '联合费用：管道＋光缆＋分支井'}
    def draw(ax, key):
        r = result[key]
        if not buildings.empty:
            buildings.plot(ax=ax, facecolor='#e9edf1', edgecolor='#c7d0d9', linewidth=.6, zorder=1)
        if not roads.empty:
            roads.plot(ax=ax, color='#aebbc6', linewidth=.8, zorder=2)
        for edge in r['edges']:
            xy = edge['coordinates']; load = edge['load']
            blocked = key == 'original_c' and edge['a'] in r.get('nonterminal_building_intersection_premises', [])
            blocked = blocked or (key == 'original_c' and edge['b'] in r.get('nonterminal_building_intersection_premises', []))
            ax.plot([p[0] for p in xy], [p[1] for p in xy],
                    color='#bd4358' if blocked else '#e0822d' if load > 1 else '#2395a1',
                    linestyle='--' if blocked else '-', linewidth=1.1+min(load, 6)*.48, zorder=4)
            if load > 1 and edge['length_m'] > 13:
                ax.text((xy[0][0]+xy[1][0])/2, (xy[0][1]+xy[1][1])/2, f'{load}缆',
                        fontsize=8, color='#915018', bbox={'facecolor': 'white', 'edgecolor': 'none', 'alpha': .8}, zorder=7)
        for i, (t, point) in enumerate(terminals.items()):
            ax.scatter(point.x, point.y, c='#326fa1', s=25, zorder=6)
            ax.annotate(t[-3:], point.coords[0], xytext=(4, -12 if i%2 else 5),
                        textcoords='offset points', fontsize=8, color='#244860', zorder=7)
        ax.scatter(root.x, root.y, marker='s', c='#263c49', s=65, zorder=8)
        ax.annotate('原支撑 '+result['support'].split('.')[-1], root.coords[0],
                    xytext=(5, -18), textcoords='offset points', fontsize=9)
        for i, n in enumerate(r['chambers'], 1):
            xy = r['node_coordinates'][n]
            ax.scatter(*xy, marker='D', s=48, color='#b9435a', edgecolor='white', linewidth=.7, zorder=8)
            ax.annotate(f'J{i}', xy, xytext=(4, 5), textcoords='offset points', color='#9a2d45', fontsize=8, zorder=9)
        ax.set_xlim(x0, x1); ax.set_ylim(y0, y1); ax.set_aspect('equal'); ax.axis('off')
        note = (f"｜{r['nonterminal_building_intersections']}条非目标建筑面相交待核" if key == 'original_c' and r.get('nonterminal_building_intersections') else
                '｜限时可行解，未证最优' if r['status'] == 'AUDITED_INCUMBENT' else
                '｜给定单井候选族已穷举' if r['status'] == 'FINITE_ONE_HUB_FAMILY_OPTIMAL' else '')
        ax.set_title(titles[key]+f"\n管道 {r['civil_m']:.1f}m｜光缆 {r['cable_m']:.1f}m｜分支井 {len(r['chambers'])}"
                     +f"\n显示价试算 Rp {r['total_cost']/1e6:.2f} 百万"+note, fontsize=11, pad=12)
        ax.plot([x0+5, x0+25], [y0+4, y0+4], color='#4c6474', linewidth=2)
        ax.text(x0+15, y0+6, '20m', ha='center', fontsize=8)
    handles = [Line2D([], [], color='#e0822d', linewidth=4, label='共用管段（标注通过的独立光缆数）'),
               Line2D([], [], color='#2395a1', linewidth=2, label='单户末端管段'),
               Line2D([], [], marker='D', color='#b9435a', linestyle='', label='拟新增物理分支井，非光学分光器'),
               Line2D([], [], color='#bd4358', linestyle='--', label='原C与非目标建筑面相交，待核查'),
               Line2D([], [], marker='o', color='#326fa1', linestyle='', label='原始IMB点，编号为ID末三位')]
    fig, axes = plt.subplots(2, 2, figsize=(15, 15), facecolor='white')
    fig.subplots_adjust(left=.04, right=.97, top=.86, bottom=.12, hspace=.3, wspace=.12)
    for ax, key in zip(axes.flat, titles):
        draw(ax, key)
    fig.suptitle('印尼 '+result['parent']+' 接入：共享土建真实坐标对照', fontsize=20, y=.975, weight='bold', color='#214351')
    fig.text(.055, .938, f"同一{len(terminals)}个IMB、原支撑{result['support']}与光学服务盒体｜只研究最后一段，保留原上游光路", fontsize=10)
    fig.text(.055, .912, '假设地下敷设；共用管道仅建一次，各根光缆分别计长。空白区域通行权、地下障碍及管容量尚未确认。', fontsize=10, color='#536a77')
    fig.legend(handles=handles, loc='lower left', bbox_to_anchor=(.045, .05), ncol=2, frameon=False, fontsize=10)
    fig.text(.055, .033, '价格为异地公开显示价研究口径，税额未统一；井安装、运费、额外拉线井、弯曲/拉力、余缆等未计。', fontsize=9, color='#647984')
    fig.text(.055, .016, '有限候选图求解，不代表连续空间或全区最优。底图 © OpenStreetMap contributors · ODbL 1.0 · 2026-10-20快照', fontsize=9, color='#647984')
    for extension in ['png', 'pdf']:
        fig.savefig(output/('印尼_共享管道_四方案实际连线对比.'+extension), dpi=170)
    plt.close(fig)
    fig, ax = plt.subplots(figsize=(10, 11), facecolor='white')
    fig.subplots_adjust(top=.84, bottom=.15)
    draw(ax, 'joint')
    fig.suptitle(f'本组{len(terminals)}点：计入共享土建的联合候选', fontsize=20, y=.965, color='#214351')
    fig.legend(handles=handles, loc='lower left', bbox_to_anchor=(.07, .03), fontsize=9, frameon=False)
    fig.text(.09, .015, '待审核；非施工图。范围、单价与未计项目见四方案对比图和报告。', fontsize=9)
    fig.savefig(output/'印尼_共享管道_联合费用实际连线.png', dpi=180)
    plt.close(fig)
