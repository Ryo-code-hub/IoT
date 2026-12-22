"""Matplotlib canvases embedded in the analysis GUI.

Each canvas owns exactly one figure and knows how to draw one analysis result and how to
export itself. Styling comes from :mod:`common.theme`, so the charts match the other ends.
"""

from __future__ import annotations

from datetime import timedelta

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.dates import AutoDateLocator, ConciseDateFormatter
from matplotlib.figure import Figure

from common.theme import ACCENT, ACCENT_DARK, BORDER, CHART_DPI, INK, METRIC_COLORS, MUTED, WARN

from .data_source import (
    CorrelationData,
    ForecastData,
    METRIC_LABELS,
    TrendData,
)


def _format_time_axis(ax) -> None:
    locator = AutoDateLocator(minticks=4, maxticks=8)
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(ConciseDateFormatter(locator))
    for label in ax.get_xticklabels():
        label.set_rotation(0)


class BaseChart(FigureCanvasQTAgg):
    """Common figure plumbing: sizing, tight layout and PNG export."""

    def __init__(self, height: float = 4.2) -> None:
        self.figure = Figure(figsize=(8.6, height), dpi=CHART_DPI, layout="constrained")
        super().__init__(self.figure)
        self.setMinimumHeight(int(height * CHART_DPI * 0.75))

    def reset(self) -> None:
        self.figure.clear()

    def draw_message(self, text: str) -> None:
        self.reset()
        ax = self.figure.add_subplot(111)
        ax.axis("off")
        ax.text(0.5, 0.5, text, ha="center", va="center", color=MUTED, fontsize=11,
                transform=ax.transAxes, wrap=True)
        self.draw_idle()

    def export(self, path: str) -> None:
        self.figure.savefig(path, dpi=200, bbox_inches="tight", facecolor=self.figure.get_facecolor())


class TrendChart(BaseChart):
    """Historical trend: raw observations plus an optional hourly/daily mean line."""

    def render(self, data: TrendData) -> None:
        self.reset()
        ax = self.figure.add_subplot(111)
        color = METRIC_COLORS[data.metric]
        label = METRIC_LABELS[data.metric]
        unit = data.unit

        if data.values:
            ax.plot(data.times, data.values, color="#C3CDD8", linewidth=0.6,
                    label=f"{label}原始观测")
        if data.mean_values:
            ax.plot(data.mean_times, data.mean_values, color=color, linewidth=2.0,
                    label=f"{label}{data.freq_label}")
        elif data.values:
            ax.plot(data.times, data.values, color=color, linewidth=1.6, label=f"{label}观测")

        ax.set_ylabel(f"{label} ({unit})")
        ax.set_title(f"{label}历史趋势", loc="left", fontweight="bold")
        _format_time_axis(ax)
        ax.margins(x=0.01)
        ax.legend(loc="upper right")
        ax.text(0.005, -0.16,
                f"有效观测 {data.observed} 条 · 内部插补 {data.imputed} 条 · 单位 {unit}",
                transform=ax.transAxes, fontsize=8.5, color=MUTED)
        self.draw_idle()


class ForecastChart(BaseChart):
    """Prediction curve against the real observations, with metrics and residuals."""

    def render(self, data: ForecastData) -> None:
        self.reset()
        grid = self.figure.add_gridspec(2, 1, height_ratios=[3, 1], hspace=0.18)
        ax = self.figure.add_subplot(grid[0])
        ax_res = self.figure.add_subplot(grid[1], sharex=ax)
        color = METRIC_COLORS[data.metric]
        label = METRIC_LABELS[data.metric]

        # Only the last week of the training window is drawn: a four-month training span would
        # squash the test week into a few pixels.
        train_times, train_actual, train_fitted = data.train_times, data.train_actual, data.train_fitted
        if train_times and data.test_times:
            window_start = data.test_times[0] - timedelta(days=7)
            keep = [i for i, stamp in enumerate(train_times) if stamp >= window_start]
            if keep:
                start = keep[0]
                train_times = train_times[start:]
                train_actual = train_actual[start:]
                train_fitted = train_fitted[start:]

        if train_actual:
            ax.plot(train_times, train_actual, color="#B6C2CF", linewidth=1.0,
                    label="训练期真实值")
        if train_fitted:
            ax.plot(train_times, train_fitted, color=color, linewidth=1.1,
                    linestyle="--", label="训练期拟合值")
        if data.test_actual:
            ax.plot(data.test_times, data.test_actual, color=INK, linewidth=1.6, label="测试期真实值")
        if data.test_predicted:
            ax.plot(data.test_times, data.test_predicted, color=WARN, linewidth=2.0, label="预测值")
        if data.cutoff is not None and data.test_times:
            first, last = data.test_times[0], data.test_times[-1]
            if first <= data.cutoff <= last:
                ax.axvline(data.cutoff, color=BORDER, linewidth=1.2, linestyle=":")
                ax.annotate("预测起点", xy=(data.cutoff, 0.02), xycoords=("data", "axes fraction"),
                            xytext=(4, 0), textcoords="offset points", fontsize=8.5,
                            color=MUTED, va="bottom")

        ax.set_ylabel(f"{label} ({data.unit})")
        ax.set_title(f"{label}预测曲线 vs 真实曲线（模型：{data.model}）", loc="left",
                     fontweight="bold")
        _format_time_axis(ax)
        ax.legend(loc="upper left", ncol=2)
        ax.margins(x=0.01)
        ax.tick_params(labelbottom=False)

        metrics = data.metrics or {}

        def fmt(value, digits: int) -> str:
            return "—" if value is None else f"{value:.{digits}f}"

        text = "\n".join([
            "R²   " + fmt(metrics.get("r2"), 4),
            "RMSE " + fmt(metrics.get("rmse"), 3) + f" {data.unit}",
            "MAE  " + fmt(metrics.get("mae"), 3) + f" {data.unit}",
            f"样本 {metrics.get('n_observed', 0)}",
            data.horizon_note,
        ])
        ax.text(0.985, 0.97, text, transform=ax.transAxes, ha="right", va="top", fontsize=8.5,
                color=INK,
                bbox=dict(boxstyle="round,pad=0.45", facecolor="#F7F9FC", edgecolor=BORDER))

        if data.test_actual and data.test_predicted:
            actual = np.asarray(data.test_actual, dtype=float)
            predicted = np.asarray(data.test_predicted, dtype=float)
            residual = actual - predicted
            ax_res.axhline(0, color=BORDER, linewidth=1.0)
            ax_res.bar(data.test_times, residual, width=0.03, color=WARN, alpha=0.75)
            ax_res.set_ylabel("残差", fontsize=9)
            ax_res.margins(x=0.01)
            _format_time_axis(ax_res)
        else:
            ax_res.axis("off")
            ax_res.text(0.5, 0.5, "测试期无实测值，无法计算残差", ha="center", va="center",
                        color=MUTED, fontsize=9, transform=ax_res.transAxes)
        self.draw_idle()


class CorrelationChart(BaseChart):
    """Pearson heat map plus a regression scatter for one metric pair."""

    def render(self, data: CorrelationData) -> None:
        self.reset()
        grid = self.figure.add_gridspec(1, 2, width_ratios=[1, 1.35], wspace=0.28)
        ax_map = self.figure.add_subplot(grid[0])
        ax_scatter = self.figure.add_subplot(grid[1])

        matrix = np.asarray(data.matrix, dtype=float)
        image = ax_map.imshow(matrix, cmap="RdBu_r", vmin=-1, vmax=1)
        ax_map.set_xticks(range(len(data.labels)), data.labels)
        ax_map.set_yticks(range(len(data.labels)), data.labels)
        ax_map.set_title("温/湿/气压 Pearson 相关矩阵", loc="left", fontweight="bold")
        ax_map.grid(False)
        for i in range(matrix.shape[0]):
            for j in range(matrix.shape[1]):
                value = matrix[i, j]
                if np.isfinite(value):
                    ax_map.text(j, i, f"{value:.2f}", ha="center", va="center", fontsize=9,
                                color="#FFFFFF" if abs(value) > 0.55 else INK)
        bar = self.figure.colorbar(image, ax=ax_map, fraction=0.046, pad=0.04)
        bar.outline.set_edgecolor(BORDER)
        bar.ax.tick_params(labelsize=8)

        x_label = METRIC_LABELS[data.x_field]
        y_label = METRIC_LABELS[data.y_field]
        if data.scatter_x:
            ax_scatter.scatter(data.scatter_x, data.scatter_y, s=10, alpha=0.45,
                               color=ACCENT, edgecolors="none", label="样本点")
            regression = data.regression or {}
            slope = regression.get("slope")
            intercept = regression.get("intercept")
            if slope is not None and intercept is not None and data.scatter_x:
                xs = np.linspace(min(data.scatter_x), max(data.scatter_x), 50)
                ax_scatter.plot(xs, slope * xs + intercept, color=WARN, linewidth=2.0,
                                label="最小二乘回归")
                r2 = regression.get("r2")
                r2_text = "—" if r2 is None else f"{r2:.4f}"
                formula = (f"y = {slope:.4f}x {intercept:+.3f}\n"
                           f"R² = {r2_text}   n = {regression.get('n', 0)}")
                ax_scatter.text(0.03, 0.97, formula, transform=ax_scatter.transAxes, va="top",
                                fontsize=8.5, color=INK,
                                bbox=dict(boxstyle="round,pad=0.4", facecolor="#F7F9FC",
                                          edgecolor=BORDER))
            ax_scatter.legend(loc="lower right")
        else:
            ax_scatter.axis("off")
            ax_scatter.text(0.5, 0.5, "该时段没有成对观测值", ha="center", va="center",
                            color=MUTED, fontsize=10, transform=ax_scatter.transAxes)
        ax_scatter.set_xlabel(f"{x_label}")
        ax_scatter.set_ylabel(f"{y_label}")
        ax_scatter.set_title(f"{x_label} — {y_label} 散点与回归", loc="left", fontweight="bold")
        self.draw_idle()
