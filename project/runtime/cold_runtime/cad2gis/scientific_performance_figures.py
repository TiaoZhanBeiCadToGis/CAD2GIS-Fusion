"""Render standalone scientific figures for CAD workload and conversion cost."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Mapping, Sequence

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import font_manager
from matplotlib.transforms import ScaledTranslation


plt.rcParams["font.family"] = "sans-serif"
plt.rcParams["svg.fonttype"] = "none"
plt.rcParams["pdf.fonttype"] = 42
plt.rcParams.update(
    {
        "svg.fonttype": "none",
        "pdf.fonttype": 42,
        "font.size": 8.5,
        "axes.linewidth": 0.8,
        "axes.spines.right": False,
        "axes.spines.top": False,
        "axes.unicode_minus": False,
        "legend.frameon": False,
        "xtick.major.width": 0.8,
        "ytick.major.width": 0.8,
    }
)


INK = "#183142"
MUTED = "#667987"
GRID = "#DCE5EA"
MOROCCO = "#2385A4"
INDONESIA = "#DF852F"
NEUTRAL = "#AAB8C1"
CJK_FONT_CANDIDATES = (
    "Microsoft YaHei",
    "Noto Sans CJK SC",
    "Source Han Sans SC",
    "SimHei",
    "WenQuanYi Zen Hei",
)

COMPLEXITY_METRICS: tuple[tuple[str, str], ...] = (
    ("cad_entities", "源CAD实体"),
    ("input_primitives", "输入图元"),
    ("cleaned_primitives", "清洗后图元"),
    ("annotations", "文本与标注"),
    ("processing_objects", "处理对象"),
    ("output_features", "GIS输出要素"),
)


def configure_cjk_font(preferred: str | None = None) -> str:
    """Select an installed CJK font or fail explicitly instead of emitting tofu."""
    available = {entry.name for entry in font_manager.fontManager.ttflist}
    candidates = (preferred,) if preferred is not None else CJK_FONT_CANDIDATES
    selected = next((name for name in candidates if name in available), None)
    if selected is None:
        requested = preferred or ", ".join(CJK_FONT_CANDIDATES)
        raise RuntimeError(f"No CJK font is installed. Install one of: {requested}")
    plt.rcParams["font.sans-serif"] = [selected, "DejaVu Sans"]
    return selected


def _nice_upper(value: float, step: float) -> float:
    return max(step, math.ceil(value / step) * step)


def load_audited_counts(report_path: str | Path) -> dict[str, int]:
    """Read traceable workload counts from one delivery report."""
    report = json.loads(Path(report_path).read_text(encoding="utf-8"))
    counters = report["counters"]
    assembly = report["object_assembly"]
    return {
        "cad_entities": int(counters["cad_entities_total"]),
        "input_primitives": int(counters["input_primitives"]),
        "cleaned_primitives": int(counters["cleaned_primitives"]),
        "annotations": int(counters["annotations"]),
        "processing_objects": int(assembly["objects_total"]),
        "output_features": int(counters["output_features"]),
    }


def build_complexity_rows(
    morocco: Mapping[str, float],
    indonesia: Mapping[str, float],
) -> list[dict[str, object]]:
    """Build the six auditable rows used by the relative-workload figure."""
    rows: list[dict[str, object]] = []
    for key, label in COMPLEXITY_METRICS:
        morocco_value = int(morocco[key])
        indonesia_value = int(indonesia[key])
        rows.append(
            {
                "key": key,
                "label": label,
                "morocco": morocco_value,
                "indonesia": indonesia_value,
                "ratio": round(indonesia_value / morocco_value, 2),
            }
        )
    return rows


def _panel_label(ax, label: str) -> None:
    offset = ScaledTranslation(-12 / 72, 7 / 72, ax.figure.dpi_scale_trans)
    ax.text(
        0,
        1,
        label,
        transform=ax.transAxes + offset,
        fontsize=10,
        fontweight="bold",
        color=INK,
        ha="left",
        va="bottom",
    )


def _figure_header(fig, title: str, subtitle: str) -> None:
    fig.text(
        0.055,
        0.94,
        title,
        fontsize=13.5,
        fontweight="bold",
        color=INK,
        ha="left",
        va="top",
    )
    fig.text(
        0.055,
        0.875,
        subtitle,
        fontsize=8.2,
        color=MUTED,
        ha="left",
        va="top",
    )


def _style_axis(ax) -> None:
    ax.spines["left"].set_color(INK)
    ax.spines["bottom"].set_color(INK)
    ax.tick_params(colors=MUTED, labelsize=8)


def _export_figure(fig, output_base: Path, dpi: int) -> list[Path]:
    svg_path = output_base.with_suffix(".svg")
    pdf_path = output_base.with_suffix(".pdf")
    png_path = output_base.with_suffix(".png")
    fig.savefig(svg_path, facecolor="white")
    fig.savefig(pdf_path, facecolor="white")
    fig.savefig(png_path, facecolor="white", dpi=dpi)
    plt.close(fig)
    return [svg_path, pdf_path, png_path]


def _render_complexity(
    countries: Mapping[str, Mapping[str, object]],
    output_base: Path,
    dpi: int,
) -> list[Path]:
    rows = build_complexity_rows(countries["morocco"], countries["indonesia"])
    fig, ax = plt.subplots(figsize=(7.09, 4.25))
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.22, right=0.94, bottom=0.18, top=0.73)
    _figure_header(
        fig,
        "印尼样例在全部可核验工作量指标上更高",
        "相对工作量以摩洛哥样例为基准（=1）；端点标注为原始计数，右侧标注为印尼/摩洛哥倍数。",
    )

    y = np.arange(len(rows))[::-1]
    ratios = np.asarray([float(row["ratio"]) for row in rows])
    ax.hlines(y, 1, ratios, color=NEUTRAL, linewidth=2.0, zorder=1)
    ax.scatter(np.ones_like(y), y, s=50, color=MOROCCO, edgecolor="white", linewidth=0.8, zorder=3)
    ax.scatter(ratios, y, s=58, color=INDONESIA, edgecolor="white", linewidth=0.8, zorder=3)

    for yi, row in zip(y, rows):
        ratio = float(row["ratio"])
        ax.text(
            1.0,
            yi + 0.22,
            f"{int(row['morocco']):,}",
            fontsize=7.4,
            color=MOROCCO,
            ha="center",
            va="bottom",
        )
        ax.text(
            ratio + 0.22,
            yi + 0.22,
            f"{int(row['indonesia']):,}   {ratio:.2f}×",
            fontsize=7.6,
            fontweight="bold",
            color=INDONESIA,
            ha="left",
            va="bottom",
        )

    ax.set_yticks(y)
    ax.set_yticklabels([str(row["label"]) for row in rows], color=INK, fontsize=8.7)
    xmax = _nice_upper(float(ratios.max()) * 1.18, 4)
    ax.set_xlim(0, xmax)
    ax.set_xticks(np.linspace(0, xmax, 5))
    ax.set_xlabel("相对工作量（摩洛哥 = 1）", color=INK, labelpad=7)
    ax.tick_params(axis="y", length=0, pad=7)
    _style_axis(ax)
    ax.text(
        0.02,
        1.06,
        "●  摩洛哥",
        transform=ax.transAxes,
        color=MOROCCO,
        fontsize=8.3,
        fontweight="bold",
        ha="left",
        va="bottom",
    )
    ax.text(
        0.18,
        1.06,
        "●  印尼",
        transform=ax.transAxes,
        color=INDONESIA,
        fontsize=8.3,
        fontweight="bold",
        ha="left",
        va="bottom",
    )
    fig.text(
        0.055,
        0.045,
        "计数来自两份交付报告；这些指标描述样例工作量，不合成为主观复杂度总分。",
        fontsize=7.3,
        color=MUTED,
        ha="left",
        va="bottom",
    )
    return _export_figure(fig, output_base, dpi)


def _render_stage_bottlenecks(
    countries: Mapping[str, Mapping[str, object]],
    output_base: Path,
    dpi: int,
) -> list[Path]:
    fig, axes = plt.subplots(1, 2, figsize=(7.09, 3.65))
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.105, right=0.97, bottom=0.24, top=0.70, wspace=0.43)
    _figure_header(
        fig,
        "处理瓶颈由CAD解析转向字段收敛与几何预处理",
        "各面板仅列出原图中标注的前三主要阶段；横轴采用统一尺度，阶段耗时均为近似中位数。",
    )

    stage_max = max(
        float(value)
        for key in ("morocco", "indonesia")
        for _, value in countries[key]["stages"]
    )
    xmax = _nice_upper(stage_max * 1.18, 10)
    for panel, key, color, label in zip(
        axes,
        ("morocco", "indonesia"),
        (MOROCCO, INDONESIA),
        ("a", "b"),
    ):
        stages = [(str(name), float(value)) for name, value in countries[key]["stages"]]
        stages = sorted(stages, key=lambda item: item[1])
        names = [name for name, _ in stages]
        values = [value for _, value in stages]
        ypos = np.arange(len(stages))
        panel.barh(ypos, values, height=0.52, color=color, alpha=0.92, zorder=2)
        for yi, value in zip(ypos, values):
            inside = value >= 50
            panel.text(
                value - 1.4 if inside else value + 1.0,
                yi,
                f"≈{value:g} s",
                fontsize=7.8,
                fontweight="bold",
                color="white" if inside else color,
                ha="right" if inside else "left",
                va="center",
            )
        panel.set_yticks(ypos)
        panel.set_yticklabels(names, fontsize=8.2, color=INK)
        panel.set_xlim(0, xmax)
        panel.set_xticks(np.linspace(0, xmax, 4))
        panel.set_xlabel("阶段耗时（秒）", color=INK, labelpad=6)
        panel.set_title(str(countries[key]["label"]), loc="left", fontsize=10.5, fontweight="bold", color=INK, pad=11)
        panel.tick_params(axis="y", length=0, pad=5)
        _style_axis(panel)
        _panel_label(panel, label)

    fig.text(
        0.055,
        0.055,
        "注：阶段值由既有统计图读取并四舍五入，不是完整阶段分解；未列出阶段不能按0秒解释。",
        fontsize=7.3,
        color=MUTED,
        ha="left",
        va="bottom",
    )
    return _export_figure(fig, output_base, dpi)


def _draw_resource_panel(
    ax,
    countries: Mapping[str, Mapping[str, object]],
    *,
    median_key: str,
    p95_key: str,
    xlabel: str,
    xlim: tuple[float, float],
    xticks: Sequence[float],
) -> None:
    specs = (
        ("morocco", 1, MOROCCO),
        ("indonesia", 0, INDONESIA),
    )
    for key, yi, color in specs:
        median = float(countries[key][median_key])
        p95 = float(countries[key][p95_key])
        near_right_edge = p95 >= 0.82 * xlim[1]
        label_x = median - 0.025 * xlim[1] if near_right_edge else median
        label_ha = "right" if near_right_edge else "center"
        ax.hlines(yi, 0, median, color=GRID, linewidth=2.1, zorder=1)
        ax.hlines(yi, median, p95, color=color, linewidth=3.3, zorder=2)
        ax.scatter(median, yi, s=58, color=color, edgecolor="white", linewidth=0.8, zorder=3)
        ax.vlines(p95, yi - 0.12, yi + 0.12, color=INK, linewidth=1.3, zorder=3)
        ax.text(
            label_x,
            yi + 0.22,
            f"中位数 {median:.2f}",
            fontsize=7.5,
            fontweight="bold",
            color=color,
            ha=label_ha,
            va="bottom",
        )
        ax.text(
            p95 - 0.025 * xlim[1] if near_right_edge else p95,
            yi - 0.23,
            f"P95 {p95:.2f}",
            fontsize=7.1,
            color=INK,
            ha=label_ha,
            va="top",
        )
    ax.set_yticks([1, 0])
    ax.set_yticklabels(["摩洛哥", "印尼"], fontsize=8.7, color=INK)
    ax.set_xlim(*xlim)
    ax.set_xticks(xticks)
    ax.set_ylim(-0.55, 1.55)
    ax.set_xlabel(xlabel, color=INK, labelpad=6)
    ax.tick_params(axis="y", length=0, pad=6)
    _style_axis(ax)


def _render_resources(
    countries: Mapping[str, Mapping[str, object]],
    output_base: Path,
    dpi: int,
) -> list[Path]:
    fig, axes = plt.subplots(1, 2, figsize=(7.09, 3.35))
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.10, right=0.97, bottom=0.25, top=0.67, wspace=0.34)
    _figure_header(
        fig,
        "更高工作量对应更长转换耗时与更高峰值内存",
        "圆点表示10次运行的中位数，端帽表示P95；两项资源指标分面展示，避免双坐标轴。",
    )

    time_max = _nice_upper(
        max(float(countries[key]["p95_seconds"]) for key in ("morocco", "indonesia")) * 1.12,
        20,
    )
    memory_max = _nice_upper(
        max(float(countries[key]["p95_memory_mib"]) for key in ("morocco", "indonesia")) * 1.12,
        100,
    )
    _draw_resource_panel(
        axes[0],
        countries,
        median_key="median_seconds",
        p95_key="p95_seconds",
        xlabel="完整转换耗时（秒）",
        xlim=(0, time_max),
        xticks=np.linspace(0, time_max, 4),
    )
    _draw_resource_panel(
        axes[1],
        countries,
        median_key="median_memory_mib",
        p95_key="p95_memory_mib",
        xlabel="进程树峰值 RSS（MiB）",
        xlim=(0, memory_max),
        xticks=np.linspace(0, memory_max, 4),
    )
    axes[0].set_title("完整转换耗时", loc="left", fontsize=10.2, fontweight="bold", color=INK, pad=10)
    axes[1].set_title("峰值内存", loc="left", fontsize=10.2, fontweight="bold", color=INK, pad=10)
    _panel_label(axes[0], "a")
    _panel_label(axes[1], "b")
    fig.text(
        0.055,
        0.055,
        "同一冻结基线；每份图纸连续运行10次，排除1次预热。仅说明两个样例的对应关系，不作总体相关性推断。",
        fontsize=7.3,
        color=MUTED,
        ha="left",
        va="bottom",
    )
    return _export_figure(fig, output_base, dpi)


def render_scientific_figure_bundle(
    *,
    countries: Mapping[str, Mapping[str, object]],
    output_dir: str | Path,
    dpi: int = 600,
    font_family: str | None = None,
) -> list[Path]:
    """Export three independent figures as editable SVG, PDF, and PNG."""
    configure_cjk_font(font_family)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[Path] = []
    outputs.extend(
        _render_complexity(
            countries,
            output_dir / "fig1_complexity",
            dpi,
        )
    )
    outputs.extend(
        _render_stage_bottlenecks(
            countries,
            output_dir / "fig2_stage_bottlenecks",
            dpi,
        )
    )
    outputs.extend(
        _render_resources(
            countries,
            output_dir / "fig3_resources",
            dpi,
        )
    )
    return outputs


def load_benchmark_summary(path: str | Path) -> dict[str, object]:
    """Load the versioned aggregate benchmark evidence used by the figures."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if payload.get("schema_version") != 1:
        raise ValueError("Unsupported benchmark summary schema")
    countries = payload.get("countries")
    if not isinstance(countries, dict) or set(countries) != {"morocco", "indonesia"}:
        raise ValueError("Benchmark summary must contain Morocco and Indonesia")
    required = {
        "label",
        "median_seconds",
        "p95_seconds",
        "median_memory_mib",
        "p95_memory_mib",
        "stages",
    }
    for country, values in countries.items():
        if not isinstance(values, dict) or not required.issubset(values):
            raise ValueError(f"Benchmark summary is incomplete for {country}")
    return payload


def build_default_countries(
    repo_root: str | Path,
    *,
    benchmark_path: str | Path | None = None,
) -> dict[str, dict[str, object]]:
    """Combine audited delivery counts with a versioned benchmark summary."""
    repo_root = Path(repo_root)
    benchmark_path = (
        Path(benchmark_path)
        if benchmark_path is not None
        else repo_root / "project/data/reference/benchmarks/cad_conversion_performance_20260918.json"
    )
    benchmark = load_benchmark_summary(benchmark_path)
    performance = benchmark["countries"]
    reports = {
        "morocco": repo_root
        / "project/data/output/final/Morocco/AGA-Al Baraka TR2-含坐标系_report.json",
        "indonesia": repo_root
        / "project/data/output/final/Indonesia/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO_report.json",
    }
    return {
        "morocco": {
            **load_audited_counts(reports["morocco"]),
            **performance["morocco"],
        },
        "indonesia": {
            **load_audited_counts(reports["indonesia"]),
            **performance["indonesia"],
        },
    }


def main() -> int:
    repo_root = Path(__file__).resolve().parents[2]
    output_dir = repo_root / "project/docs/figures/cad_complexity_performance"
    benchmark_path = repo_root / "project/data/reference/benchmarks/cad_conversion_performance_20260918.json"
    benchmark = load_benchmark_summary(benchmark_path)
    countries = build_default_countries(repo_root, benchmark_path=benchmark_path)
    render_scientific_figure_bundle(
        countries=countries,
        output_dir=output_dir,
        dpi=600,
    )
    source = {
        "countries": countries,
        "metadata": benchmark["metadata"],
    }
    (output_dir / "source_data.json").write_text(
        json.dumps(source, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
