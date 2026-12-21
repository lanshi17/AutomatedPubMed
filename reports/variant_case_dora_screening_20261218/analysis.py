#!/usr/bin/env python3
"""Build the Variant-case DORA screening analysis report.

Reads downloaded screening results + corpus index, generates four complex
multi-panel figures, summary tables, and a self-contained HTML/Markdown report.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import gridspec
from matplotlib.colors import LogNorm, LinearSegmentedColormap
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch, Rectangle
import numpy as np
import pandas as pd
from scipy import stats
import statsmodels.api as sm

ROOT = Path(__file__).resolve().parents[2]
SCREEN = ROOT / 'downloads' / 'screening_variant_case_dora'
INDEX = ROOT / 'downloads' / 'index.csv'
OUT = Path(__file__).resolve().parent
FIG = OUT / 'figures'
TAB = OUT / 'tables'
FIG.mkdir(exist_ok=True)
TAB.mkdir(exist_ok=True)

plt.rcParams.update({
    'font.sans-serif': ['Noto Sans CJK SC', 'WenQuanYi Zen Hei', 'DejaVu Sans'],
    'axes.unicode_minus': False,
    'figure.dpi': 120,
    'savefig.dpi': 220,
    'axes.titlesize': 14,
    'axes.titleweight': 'bold',
    'axes.labelsize': 11,
    'axes.facecolor': '#fbfcfd',
    'figure.facecolor': 'white',
    'axes.edgecolor': '#4a5568',
    'axes.linewidth': 0.8,
    'grid.color': '#d9e2ec',
    'grid.linewidth': 0.8,
    'xtick.labelsize': 9,
    'ytick.labelsize': 9,
})

# Palette
C_ACCEPT = '#0f8b8d'
C_CASE_REVIEW = '#7bc4a4'
C_INSUFF = '#e9c46a'
C_NONCASE_VAR = '#ee8959'
C_VAR_REVIEW = '#b56576'
C_NEG = '#9aa5b1'
C_DARK = '#1f2933'
C_BLUE = '#2b6cb0'

DEC_ORDER = ['case', 'insufficient', 'non-case']
VAR_ORDER = ['variant', 'variant_review', 'no_variant']
DEC_LABEL = {'case': 'case 阳性', 'insufficient': 'case 复核带', 'non-case': 'case 阴性'}
VAR_LABEL = {'variant': 'variant 阳性', 'variant_review': 'variant 复核带', 'no_variant': 'variant 阴性'}
FINAL_GROUP = {
    'case_variant': ('双头阳性', C_ACCEPT),
    'case_variant_review': ('病例阳性 + 变异复核', C_CASE_REVIEW),
    'insufficient_variant': ('病例复核 + 变异阳性', C_INSUFF),
    'insufficient_variant_review': ('双头复核带', C_VAR_REVIEW),
    'non-case_variant': ('非病例 + 变异阳性', C_NONCASE_VAR),
    'non-case_variant_review': ('非病例 + 变异复核', '#d29a6b'),
    'non-case_no_variant': ('双头阴性', C_NEG),
}


def load_data() -> pd.DataFrame:
    res = pd.read_json(SCREEN / 'results.jsonl', lines=True)
    idx = pd.read_csv(INDEX, encoding='utf-8-sig', dtype={'PMID': str}).drop_duplicates('PMID')
    res['pmid'] = res['pmid'].astype(str)
    idx['PMID'] = idx['PMID'].astype(str)
    df = res.merge(
        idx[['PMID', 'FirstAuthor', 'Source', 'Bytes', 'Pages']].rename(
            columns={'PMID': 'pmid', 'Pages': 'Pages_index', 'Bytes': 'Bytes_index'}
        ),
        how='left',
        on='pmid',
    )
    df['year_num'] = pd.to_numeric(df['year'], errors='coerce')
    df['year_plot'] = df['year_num'].clip(upper=2026)
    df['src_group'] = df['Source'].str.split(':').str[0]
    df['src_label'] = df['Source'].map({
        'zip:merge': 'zip 语料包', 'direct:10.1002': 'direct:10.1002', 'direct:10.1111': 'direct:10.1111',
        'direct:10.1007': 'direct:10.1007', 'direct:10.1186': 'direct:10.1186', 'direct:10.1159': 'direct:10.1159',
        'europepmc:oa': 'europepmc OA', 'elsevier:cdp': 'elsevier CDP', 'page:academic.oup.com': 'page:OUP',
        'page:www.ovid.com': 'page:Ovid', 'page:www.mdpi.com': 'page:MDPI',
    }).fillna(df['Source'].str.split(':').str[0].map({
        'direct': 'direct(其他)', 'page': 'page(其他)', 'europepmc': 'europepmc(其他)',
        'elsevier': 'elsevier(其他)', 'unpaywall': 'unpaywall', 'proxy': 'proxy', 'browser-act': 'browser-act',
    })).fillna(df['src_group'])
    return df


def wilson_ci(k: np.ndarray | int, n: np.ndarray | int, z: float = 1.96):
    k = np.asarray(k, dtype=float)
    n = np.asarray(n, dtype=float)
    p = np.divide(k, n, out=np.full_like(k, np.nan, dtype=float), where=n > 0)
    with np.errstate(invalid='ignore', divide='ignore'):
        denom = 1 + z * z / n
        centre = (p + z * z / (2 * n)) / denom
        half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return centre - half, centre + half


def chi_square_summary(table: pd.DataFrame):
    """table: rows with k, n."""
    arr = np.column_stack([table['k'].to_numpy(), table['n'].to_numpy() - table['k'].to_numpy()])
    chi2, p, dof, _ = stats.chi2_contingency(arr)
    n = arr.sum()
    v = math.sqrt(chi2 / (n * (min(arr.shape) - 1)))
    return chi2, p, dof, v


def save_table(df: pd.DataFrame, name: str):
    path = TAB / name
    df.to_csv(path, index=False, encoding='utf-8-sig')
    return path


def style_spines(ax):
    for side in ['top', 'right']:
        ax.spines[side].set_visible(False)


# ---------------------------------------------------------------------------
# Figure 1: overview
# ---------------------------------------------------------------------------
def figure1(df: pd.DataFrame, stats_out: dict):
    fig = plt.figure(figsize=(21, 12))
    gs = gridspec.GridSpec(2, 3, figure=fig, height_ratios=[1, 1.05], hspace=0.34, wspace=0.30,
                           left=0.055, right=0.975, top=0.925, bottom=0.075)

    # (a) screening funnel
    ax = fig.add_subplot(gs[0, 0])
    labels = ['总筛查', 'case 头阳性', '双头严格阳性', '操作保留（+fail-open）']
    vals = [stats_out['total'], stats_out['case_positive'], stats_out['accepted'], stats_out['retained']]
    colors = ['#6b7c93', '#4c9f9f', C_ACCEPT, '#1b6f72']
    y = np.arange(len(vals))
    bars = ax.barh(y, vals, color=colors, height=0.56, edgecolor='white', linewidth=1.2)
    ax.set_yticks(y)
    ax.set_yticklabels(labels)
    ax.invert_yaxis()
    ax.set_xlim(0, stats_out['total'] * 1.30)
    ax.set_xlabel('文献数')
    ax.set_title('(a) 筛选漏斗', loc='left')
    for i, v in enumerate(vals):
        pct = v / stats_out['total'] * 100
        ax.text(v + stats_out['total'] * 0.012, i, f'{v:,}  ({pct:.1f}%)', va='center', fontsize=10, color=C_DARK)
    ax.text(stats_out['total'] * 0.012, 1.44,
            f"case 非阳性: {stats_out['case_not_positive']:,}（阴性 {stats_out['noncase_n']:,} + 复核带 {stats_out['case_review_n']:,}）",
            fontsize=8.5, color='#52606d')
    ax.text(stats_out['total'] * 0.012, 2.44,
            f"case 阳性中未双阳: {stats_out['case_positive_not_accepted']:,}（均为 variant 复核带）；fail-open 增补 {stats_out['failopen_only']:,}",
            fontsize=8.5, color='#52606d')
    style_spines(ax)
    ax.grid(axis='x', alpha=0.6)
    ax.set_axisbelow(True)

    # (b) decision crosstab heatmap
    ax = fig.add_subplot(gs[0, 1])
    ct = pd.crosstab(df['case_decision'], df['variant_decision']).reindex(index=DEC_ORDER, columns=VAR_ORDER, fill_value=0)
    mat = ct.to_numpy(dtype=float)
    norm = LogNorm(vmin=max(mat[mat > 0].min(), 1), vmax=mat.max())
    im = ax.imshow(mat, cmap='YlGnBu', norm=norm, aspect='auto')
    ax.set_xticks(range(len(VAR_ORDER)))
    ax.set_xticklabels([VAR_LABEL[x] for x in VAR_ORDER], rotation=18, ha='right')
    ax.set_yticks(range(len(DEC_ORDER)))
    ax.set_yticklabels([DEC_LABEL[x] for x in DEC_ORDER])
    ax.set_xlabel('variant 头判定')
    ax.set_ylabel('case 头判定')
    ax.set_title('(b) 双头决策交叉矩阵', loc='left')
    total = len(df)
    for i in range(mat.shape[0]):
        for j in range(mat.shape[1]):
            v = int(mat[i, j])
            color = 'white' if v > 2500 else C_DARK
            ax.text(j, i - 0.08, f'{v:,}', ha='center', va='center', fontsize=11, fontweight='bold', color=color)
            ax.text(j, i + 0.22, f'{v / total:.1%}', ha='center', va='center', fontsize=8.5, color=color)
    for i, v in enumerate(ct.sum(axis=1)):
        ax.text(2.62, i, f'| {v:,}', va='center', fontsize=8.5, color='#52606d')
    for j, v in enumerate(ct.sum(axis=0)):
        ax.text(j, 2.72, f'{v:,}', ha='center', fontsize=8.5, color='#52606d')
    cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    cbar.set_label('文献数（log 色标）', fontsize=8)
    cbar.ax.tick_params(labelsize=8)
    style_spines(ax)

    # (c) acquisition source acceptance
    ax = fig.add_subplot(gs[0, 2])
    src = df.groupby('src_group').agg(n=('accepted', 'size'), k=('accepted', 'sum')).sort_values('n', ascending=False).head(8)
    src['rate'] = src['k'] / src['n']
    src = src.sort_values('rate')
    labels_map = {'direct': 'direct（DOI直链）', 'page': 'page（出版社页面）', 'europepmc': 'europepmc OA',
                  'zip': 'zip（打包语料）', 'elsevier': 'elsevier CDP', 'unpaywall': 'unpaywall',
                  'proxy': 'proxy', 'browser-act': 'browser-act'}
    src.index = [labels_map.get(x, x) for x in src.index]
    colors = plt.cm.RdYlGn(plt.Normalize(0.1, 0.9)(src['rate'].to_numpy()))
    y = np.arange(len(src))
    ax.barh(y, src['rate'] * 100, color=colors, height=0.62)
    ax.set_yticks(y)
    ax.set_yticklabels(src.index, fontsize=9)
    ax.set_xlim(0, 100)
    ax.set_xlabel('双头通过率（%）')
    ax.set_title('(c) 获取来源与通过率（Top 8）', loc='left')
    for i, (_, row) in enumerate(src.iterrows()):
        ax.text(row['rate'] * 100 + 1.2, i, f"{row['rate']:.1%}  (n={int(row['n']):,})", va='center', fontsize=8.5, color=C_DARK)
    ax.axvline(stats_out['accepted_rate'] * 100, color=C_DARK, linestyle='--', linewidth=1, alpha=0.7)
    ax.text(stats_out['accepted_rate'] * 100 + 1, len(src) - 0.35, '总体 42.5%', fontsize=8, color=C_DARK)
    style_spines(ax)
    ax.grid(axis='x', alpha=0.5)
    ax.set_axisbelow(True)

    # (d) yearly volume & acceptance (span 2 cols)
    ax = fig.add_subplot(gs[1, 0:2])
    yearly = df[df['year_plot'] >= 1980].groupby('year_plot').agg(
        n=('accepted', 'size'), k=('accepted', 'sum'), case=('case_decision', lambda s: (s == 'case').sum()),
        var=('variant_decision', lambda s: (s == 'variant').sum())).reset_index()
    yearly['rate'] = yearly['k'] / yearly['n']
    yearly['case_rate'] = yearly['case'] / yearly['n']
    yearly['var_rate'] = yearly['var'] / yearly['n']
    ax.bar(yearly['year_plot'], yearly['n'], color='#dbe4ee', edgecolor='none', width=0.82, label='年度筛查量')
    ax.set_ylabel('年度文献数', color='#52606d')
    ax.tick_params(axis='y', colors='#52606d')
    ax.set_xlabel('出版年份（2027 年 1 条并入 2026）')
    ax.set_xlim(1979, 2027)
    ax.set_title('(d) 年度筛查量与头部通过率演变（1980–2026）', loc='left')
    ax2 = ax.twinx()
    ax2.plot(yearly['year_plot'], yearly['var_rate'] * 100, color=C_NONCASE_VAR, linewidth=1.7,
             marker='o', markersize=2.8, label='variant 头阳性率')
    ax2.plot(yearly['year_plot'], yearly['rate'] * 100, color=C_ACCEPT, linewidth=2.4,
             marker='o', markersize=3.2, label='双头通过率（保留）')
    ax2.plot(yearly['year_plot'], yearly['case_rate'] * 100, color=C_BLUE, linewidth=1.2,
             linestyle=':', alpha=0.8, label='case 头阳性率')
    ax2.set_ylabel('头部阳性率（%）', color=C_DARK)
    ax2.set_ylim(0, 100)
    ax2.grid(False)
    lines1, labels1 = ax.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax.legend(lines1 + lines2, labels1 + labels2, loc='upper left', fontsize=8.5, ncol=4, frameon=False)
    ax.tick_params(axis='x', labelrotation=45)
    for s in ['top']:
        ax.spines[s].set_visible(False)
        ax2.spines[s].set_visible(False)
    ax.set_axisbelow(True)

    # (e) text availability & disposition
    ax = fig.add_subplot(gs[1, 2])
    ok = df[~df['screening_text_unavailable']]
    un = df[df['screening_text_unavailable']]
    rows = [
        ('文本可用\n(n=%s)' % f'{len(ok):,}', [int(ok['accepted'].sum()), int((~ok['accepted']).sum())], ['严格保留', '未保留'], [C_ACCEPT, '#cbd5e1']),
        ('文本不可用\n(n=%s)' % f'{len(un):,}', [int(un['accepted'].sum()), int((~un['accepted']).sum())], ['双头通过', 'fail-open 保留'], [C_ACCEPT, C_INSUFF]),
    ]
    # Use two stacked horizontal bars on a log x-axis to keep the tiny fail-open block visible.
    for i, (name, vals_, sublabels, cols) in enumerate(rows[::-1]):
        left = 0
        for v, c, sl in zip(vals_, cols, sublabels):
            if v <= 0:
                continue
            ax.barh(i, v, left=left, color=c, height=0.48, label=sl if i == 0 or True else None)
            ax.text(left + v / 2, i, f'{sl}\n{v:,}', ha='center', va='center', fontsize=8.2,
                    color='white' if c != C_INSUFF else C_DARK)
            left += v
    ax.set_yticks([0, 1])
    ax.set_yticklabels([rows[1][0], rows[0][0]])
    ax.set_xscale('log')
    ax.set_xlim(1, 60000)
    ax.set_xlabel('文献数（log 坐标）')
    ax.set_title('(e) 文本可用性与保留处置', loc='left')
    ax.text(len(ok), 1.33, f'OCR 标记 {int(df["ocr_needed"].sum()):,} 篇；提取错误 {int((df["extract_error"] != "").sum())} 篇',
            fontsize=8.5, ha='right', color='#52606d')
    style_spines(ax)
    ax.grid(axis='x', alpha=0.5)
    ax.set_axisbelow(True)

    fig.suptitle('图 1  Variant-case DORA 文献筛选总览（N = 31,229）', fontsize=18, fontweight='bold', y=0.975)
    fig.savefig(FIG / 'fig1_overview.png', bbox_inches='tight')
    plt.close(fig)


# ---------------------------------------------------------------------------
# Figure 2: decision landscape & threshold sensitivity
# ---------------------------------------------------------------------------
def figure2(df: pd.DataFrame, stats_out: dict):
    en = df[df['language'] == 'en'].copy()
    fig = plt.figure(figsize=(20, 14.5))
    outer = gridspec.GridSpec(2, 2, figure=fig, hspace=0.30, wspace=0.24,
                              left=0.06, right=0.965, top=0.93, bottom=0.065)

    # (a) joint distribution with marginals
    sub = gridspec.GridSpecFromSubplotSpec(2, 2, subplot_spec=outer[0, 0],
                                           width_ratios=[4.5, 1], height_ratios=[1, 4.5],
                                           hspace=0.04, wspace=0.04)
    ax_top = fig.add_subplot(sub[0, 0])
    ax_right = fig.add_subplot(sub[1, 1])
    ax_main = fig.add_subplot(sub[1, 0])
    hb = ax_main.hexbin(df['case_score'], df['variant_score'], gridsize=48, bins='log', cmap='YlGnBu',
                        mincnt=1, linewidths=0)
    ax_main.axvline(0.877, color=C_ACCEPT, linestyle='--', linewidth=1.6)
    ax_main.axhline(0.687, color=C_NONCASE_VAR, linestyle='--', linewidth=1.6)
    ax_main.axvline(0.827, color=C_ACCEPT, linestyle=':', linewidth=1.0, alpha=0.7)
    ax_main.axhline(0.587, color=C_NONCASE_VAR, linestyle=':', linewidth=1.0, alpha=0.7)
    ax_main.set_xlim(0, 1)
    ax_main.set_ylim(0, 1)
    ax_main.set_xlabel('case 头校准得分')
    ax_main.set_ylabel('variant 头校准得分')
    ax_main.set_title('(a) 双头得分联合分布（EN 阈值）', loc='left')
    # quadrant counts in score-threshold space
    c_pos = df['case_score'] >= 0.877
    v_pos = df['variant_score'] >= 0.687
    quad = [('双头阳性\n13,279', 0.70, 0.79), ('variant 阳性\ncase 非阳性\n5,274', 0.27, 0.80),
            ('case 阳性\nvariant 非阳性\n6', 0.70, 0.24), ('双头非阳性\n12,670', 0.27, 0.24)]
    for txt, x, y in quad:
        ax_main.text(x, y, txt, ha='center', va='center', fontsize=9.5, color=C_DARK,
                     bbox=dict(boxstyle='round,pad=0.3', fc='white', ec='#cbd5e1', alpha=0.88))
    ax_main.text(0.877, 0.97, ' case 阈值 0.877', fontsize=8, color=C_ACCEPT, rotation=90, va='top')
    ax_main.text(0.98, 0.687, 'variant 阈值 0.687 ', fontsize=8, color=C_NONCASE_VAR, ha='right', va='bottom')
    style_spines(ax_main)
    ax_main.grid(alpha=0.25)
    ax_main.set_axisbelow(True)
    ax_top.hist(df['case_score'], bins=60, color='#5c7cfa', edgecolor='white', linewidth=0.2)
    ax_top.axvline(0.877, color=C_ACCEPT, linestyle='--', linewidth=1.4)
    ax_top.set_xlim(0, 1)
    ax_top.axis('off')
    ax_right.hist(df['variant_score'], bins=60, orientation='horizontal', color='#f08c00', edgecolor='white', linewidth=0.2)
    ax_right.axhline(0.687, color=C_NONCASE_VAR, linestyle='--', linewidth=1.4)
    ax_right.set_ylim(0, 1)
    ax_right.axis('off')
    cbar = fig.colorbar(hb, ax=ax_right, fraction=0.08, pad=0.02)
    cbar.set_label('log10(文献数)', fontsize=8)
    cbar.ax.tick_params(labelsize=7)

    # (b) threshold sensitivity heatmap
    ax = fig.add_subplot(outer[0, 1])
    case_grid = np.linspace(0.60, 0.93, 28)
    var_grid = np.linspace(0.40, 0.95, 28)
    z = np.zeros((len(var_grid), len(case_grid)))
    cs = en['case_score'].to_numpy()
    vs = en['variant_score'].to_numpy()
    for i, vt in enumerate(var_grid):
        vmask = vs >= vt
        for j, ct in enumerate(case_grid):
            z[i, j] = ((cs >= ct) & vmask).mean() * 100
    cs_grid, vs_grid = np.meshgrid(case_grid, var_grid)
    contour = ax.contourf(cs_grid, vs_grid, z, levels=np.arange(0, 101, 10), cmap='RdYlGn', extend='both')
    lines = ax.contour(cs_grid, vs_grid, z, levels=[20, 40, 60, 80], colors='#334e68', linewidths=0.6)
    ax.clabel(lines, fmt='%d%%', fontsize=7)
    ax.plot([0.877], [0.687], marker='*', markersize=15, color=C_DARK, markeredgecolor='white', zorder=5)
    ax.annotate('当前阈值\ncase 0.877 × variant 0.687\n通过率 42.5%', xy=(0.877, 0.687), xytext=(0.64, 0.46),
                fontsize=8.8, arrowprops=dict(arrowstyle='->', color=C_DARK, lw=1.2),
                bbox=dict(boxstyle='round,pad=0.35', fc='white', ec='#94a3b8', alpha=0.95))
    ax.set_xlabel('case 头阈值')
    ax.set_ylabel('variant 头阈值')
    ax.set_title('(b) 阈值—通过率敏感性（英文子集 n=31,166）', loc='left')
    cb = fig.colorbar(contour, ax=ax, fraction=0.046, pad=0.03)
    cb.set_label('双头通过率（%）', fontsize=8)
    cb.ax.tick_params(labelsize=8)
    style_spines(ax)

    # (c) score distribution stacked by decisions (two rows)
    sub = gridspec.GridSpecFromSubplotSpec(2, 1, subplot_spec=outer[1, 0], hspace=0.42)
    ax_c = fig.add_subplot(sub[0])
    ax_v = fig.add_subplot(sub[1])
    bins = np.linspace(0, 1, 51)
    for ax, score_col, dec_col, order, palette, th, margin, title in [
        (ax_c, 'case_score', 'case_decision', DEC_ORDER,
         {'case': C_ACCEPT, 'insufficient': C_INSUFF, 'non-case': C_NEG}, 0.877, 0.05, '(c) case 头得分与复核带'),
        (ax_v, 'variant_score', 'variant_decision', VAR_ORDER,
         {'variant': C_ACCEPT, 'variant_review': C_VAR_REVIEW, 'no_variant': C_NEG}, 0.687, 0.10, '(d) variant 头得分与复核带'),
    ]:
        hist_by = [df.loc[df[dec_col] == d, score_col].to_numpy() for d in order]
        ax.hist(hist_by, bins=bins, stacked=True, color=[palette[d] for d in order],
                label=[DEC_LABEL.get(d, VAR_LABEL.get(d, d)) for d in order], edgecolor='white', linewidth=0.2)
        ax.axvline(th, color=C_DARK, linestyle='--', linewidth=1.5)
        ax.axvline(th - margin, color='#52606d', linestyle=':', linewidth=1.1)
        ax.axvspan(th - margin, th, color='#f6e05e', alpha=0.12)
        ax.text(th - 0.018, ax.get_ylim()[1] * 0.62, f'阈值 {th:.3f}\n复核带 [{th-margin:.3f}, {th:.3f})',
                fontsize=8, color=C_DARK, ha='right')
        ax.set_xlim(0, 1)
        ax.set_yscale('log')
        ax.set_ylabel('文献数（log）')
        ax.set_title(title, loc='left', fontsize=12)
        ax.legend(fontsize=7.5, framealpha=0.92, loc='upper left')
        style_spines(ax)
        ax.grid(axis='y', alpha=0.35)
        ax.set_axisbelow(True)
    ax_v.set_xlabel('校准得分')

    # (e) threshold tradeoff curves
    ax = fig.add_subplot(outer[1, 1])
    t_case = np.linspace(0.60, 0.95, 150)
    t_var = np.linspace(0.40, 0.95, 150)
    acc_case = [((en['case_score'] >= t) & (en['variant_score'] >= 0.687)).mean() * 100 for t in t_case]
    case_only = [(en['case_score'] >= t).mean() * 100 for t in t_case]
    acc_var = [((en['case_score'] >= 0.877) & (en['variant_score'] >= t)).mean() * 100 for t in t_var]
    var_only = [(en['variant_score'] >= t).mean() * 100 for t in t_var]
    ax.plot(t_case, case_only, color=C_BLUE, linestyle=':', linewidth=1.6, label='case 头单独阳性率（扫 case 阈值）')
    ax.plot(t_case, acc_case, color=C_ACCEPT, linewidth=2.6, label='双头通过率（扫 case 阈值）')
    ax.plot(t_var, var_only, color=C_NONCASE_VAR, linestyle=':', linewidth=1.6, label='variant 头单独阳性率（扫 variant 阈值）')
    ax.plot(t_var, acc_var, color='#b56576', linewidth=2.6, label='双头通过率（扫 variant 阈值）')
    ax.axvline(0.877, color=C_ACCEPT, linestyle='--', linewidth=1.0, alpha=0.7)
    ax.axvline(0.687, color=C_NONCASE_VAR, linestyle='--', linewidth=1.0, alpha=0.7)
    ax.scatter([0.877], [(en['case_score'] >= 0.877).mean() * 100], color=C_BLUE, zorder=5, s=35)
    ax.scatter([0.877], [((en['case_score'] >= 0.877) & (en['variant_score'] >= 0.687)).mean() * 100],
               color=C_ACCEPT, zorder=5, s=45)
    ax.scatter([0.687], [((en['case_score'] >= 0.877) & (en['variant_score'] >= 0.687)).mean() * 100],
               color='#b56576', zorder=5, s=45)
    ax.text(0.885, 5, 'case 当前阈值', fontsize=8, color=C_ACCEPT)
    ax.text(0.695, 5, 'variant 当前阈值', fontsize=8, color=C_NONCASE_VAR)
    ax.set_xlabel('被扫描的阈值')
    ax.set_ylabel('阳性率（%）')
    ax.set_xlim(0.40, 0.95)
    ax.set_ylim(0, 100)
    ax.set_title('(e) 单头阈值扫描对通过率的影响（英文子集，固定另一头当前阈值）', loc='left')
    ax.legend(fontsize=8, frameon=False, loc='lower left')
    style_spines(ax)
    ax.grid(alpha=0.4)
    ax.set_axisbelow(True)

    fig.suptitle('图 2  双头决策空间、评分分布与阈值敏感性', fontsize=18, fontweight='bold', y=0.975)
    fig.savefig(FIG / 'fig2_decision_landscape.png', bbox_inches='tight')
    plt.close(fig)


# ---------------------------------------------------------------------------
# Figure 3: time, source, journals
# ---------------------------------------------------------------------------
def figure3(df: pd.DataFrame, stats_out: dict):
    fig = plt.figure(figsize=(21, 14))
    gs = gridspec.GridSpec(2, 2, figure=fig, hspace=0.32, wspace=0.26,
                           left=0.065, right=0.97, top=0.93, bottom=0.065)

    # (a) stacked outcome areas over years
    ax = fig.add_subplot(gs[0, 0])
    y = df[df['year_plot'] >= 1980].copy()
    y['grp'] = y['final'].map({
        'case_variant': '双头阳性', 'case_variant_review': '病例+变异复核',
        'insufficient_variant': '病例复核+变异阳性', 'insufficient_variant_review': '双头复核带',
        'non-case_variant': '非病例+变异阳性', 'non-case_variant_review': '非病例+变异复核',
        'non-case_no_variant': '双头阴性',
    })
    order = ['双头阳性', '病例+变异复核', '病例复核+变异阳性', '双头复核带', '非病例+变异阳性', '非病例+变异复核', '双头阴性']
    colors = [C_ACCEPT, C_CASE_REVIEW, C_INSUFF, C_VAR_REVIEW, C_NONCASE_VAR, '#d29a6b', C_NEG]
    years = sorted(y['year_plot'].dropna().unique())
    bot = np.zeros(len(years))
    for grp, col in zip(order, colors):
        counts = y[y['grp'] == grp].groupby('year_plot').size().reindex(years, fill_value=0).to_numpy()
        ax.bar(years, counts, bottom=bot, color=col, width=0.84, label=grp)
        bot += counts
    ax.set_xlim(1979, 2027)
    ax.set_xlabel('出版年份')
    ax.set_ylabel('文献数')
    ax.set_title('(a) 年度筛选结局构成（1980–2026）', loc='left')
    ax2 = ax.twinx()
    yr = y.groupby('year_plot').agg(n=('accepted', 'size'), k=('accepted', 'sum'))
    ax2.plot(yr.index, yr['k'] / yr['n'] * 100, color='white', linewidth=2.2, marker='o', markersize=2.4,
             markeredgecolor=C_DARK, zorder=5, label='双头通过率')
    ax2.set_ylabel('双头通过率（%）')
    ax2.set_ylim(0, 100)
    ax2.grid(False)
    ax2.tick_params(axis='y', labelsize=8)
    ax.legend(fontsize=7.3, ncol=2, loc='upper left', frameon=False)
    ax2.legend(fontsize=8, loc='upper right', frameon=False)
    ax.tick_params(axis='x', labelrotation=45)
    style_spines(ax)
    ax.spines['top'].set_visible(False)
    ax2.spines['top'].set_visible(False)

    # (b) decade acceptance with Wilson CI
    ax = fig.add_subplot(gs[0, 1])
    dec = df.copy()
    dec['decade'] = (dec['year_num'] // 10 * 10).astype('Int64')
    t = dec.groupby('decade').agg(n=('accepted', 'size'), k=('accepted', 'sum'),
                                  case=('case_decision', lambda s: (s == 'case').sum()),
                                  var=('variant_decision', lambda s: (s == 'variant').sum())).reset_index()
    t = t[t['n'] > 0]
    lo, hi = wilson_ci(t['k'], t['n'])
    x = np.arange(len(t))
    ax.bar(x, t['k'] / t['n'] * 100, color='#9fd3c7', edgecolor='white', width=0.62, label='双头通过率')
    ax.errorbar(x, t['k'] / t['n'] * 100, yerr=[(t['k'] / t['n'] * 100 - lo * 100), (hi * 100 - t['k'] / t['n'] * 100)],
                fmt='none', ecolor=C_DARK, elinewidth=1.3, capsize=3)
    ax.plot(x, t['case'] / t['n'] * 100, color=C_BLUE, marker='s', markersize=4, linewidth=1.3,
            linestyle='--', label='case 头阳性率')
    ax.plot(x, t['var'] / t['n'] * 100, color=C_NONCASE_VAR, marker='^', markersize=4.5, linewidth=1.5,
            label='variant 头阳性率')
    ax.set_xticks(x)
    ax.set_xticklabels([f'{int(d)}s' for d in t['decade']])
    ax.set_ylim(0, 100)
    ax.set_ylabel('比例（%）')
    ax.set_xlabel('出版年代')
    ax.set_title('(b) 分年代通过率与 95% Wilson 置信区间', loc='left')
    for i, row in t.iterrows():
        ax.text(x[i], 3, f"n={int(row['n']):,}", ha='center', fontsize=7.5, color=C_DARK, rotation=90, va='bottom')
    ax.legend(fontsize=8, frameon=False, loc='upper left')
    style_spines(ax)
    ax.grid(axis='y', alpha=0.4)
    ax.set_axisbelow(True)

    # (c) top journals volume + rate
    ax = fig.add_subplot(gs[1, 0])
    j = df.groupby('journal').agg(n=('accepted', 'size'), k=('accepted', 'sum')).sort_values('n', ascending=False).head(20)
    j['rate'] = j['k'] / j['n']
    j = j.sort_values('n')
    j['short'] = [s if len(s) <= 28 else s[:25] + '…' for s in j.index]
    cmap = plt.cm.RdYlGn
    colors = cmap(plt.Normalize(0.1, 0.9)(j['rate'].to_numpy()))
    ybar = np.arange(len(j))
    ax.barh(ybar, j['n'], color=colors, height=0.68)
    ax.set_yticks(ybar)
    ax.set_yticklabels(j['short'], fontsize=8)
    ax.set_xlim(0, j['n'].max() * 1.36)
    ax.set_xlabel('筛查文献数')
    ax.set_title('(c) 筛查量 Top 20 期刊：体量与通过率', loc='left')
    for i, (_, row) in enumerate(j.iterrows()):
        ax.text(row['n'] + j['n'].max() * 0.012, i, f"{row['rate']:.1%}  (n={int(row['n']):,})",
                va='center', fontsize=7.6, color=C_DARK)
    sm_ = plt.cm.ScalarMappable(cmap=cmap, norm=plt.Normalize(vmin=0.1, vmax=0.9))
    sm_.set_array([])
    cb = fig.colorbar(sm_, ax=ax, fraction=0.035, pad=0.02)
    cb.set_label('双头通过率', fontsize=8)
    cb.ax.tick_params(labelsize=8)
    style_spines(ax)
    ax.grid(axis='x', alpha=0.4)
    ax.set_axisbelow(True)

    # (d) top journals x period heatmap
    ax = fig.add_subplot(gs[1, 1])
    topj = df.groupby('journal').size().sort_values(ascending=False).head(12).index.tolist()
    periods = [(2000, 2004), (2005, 2009), (2010, 2014), (2015, 2019), (2020, 2024), (2025, 2026)]
    mat = np.full((len(topj), len(periods)), np.nan)
    obs = np.zeros_like(mat)
    for i, jn in enumerate(topj):
        subj = df[df['journal'] == jn]
        for k, (a, b) in enumerate(periods):
            sub = subj[(subj['year_num'] >= a) & (subj['year_num'] <= b)]
            if len(sub) >= 10:
                mat[i, k] = sub['accepted'].mean() * 100
                obs[i, k] = len(sub)
    im = ax.imshow(np.ma.masked_invalid(mat), cmap='RdYlGn', vmin=0, vmax=100, aspect='auto')
    ax.set_xticks(range(len(periods)))
    ax.set_xticklabels([f'{a}–{b}' for a, b in periods], rotation=25, ha='right')
    ax.set_yticks(range(len(topj)))
    ax.set_yticklabels([s if len(s) <= 26 else s[:23] + '…' for s in topj], fontsize=8)
    ax.set_title('(d) Top 12 期刊 × 时期通过率热图（单元格标注 n）', loc='left')
    for i in range(len(topj)):
        for k in range(len(periods)):
            if np.isnan(mat[i, k]):
                ax.text(k, i, '—', ha='center', va='center', fontsize=8, color='#9aa5b1')
            else:
                txtcolor = 'white' if (mat[i, k] < 25 or mat[i, k] > 85) else C_DARK
                ax.text(k, i, f'{mat[i,k]:.0f}%\n({int(obs[i,k]):,})', ha='center', va='center',
                        fontsize=6.7, color=txtcolor)
    cb = fig.colorbar(im, ax=ax, fraction=0.035, pad=0.02)
    cb.set_label('双头通过率（%）', fontsize=8)
    cb.ax.tick_params(labelsize=8)
    style_spines(ax)

    fig.suptitle('图 3  时间趋势、获取来源与期刊结构', fontsize=18, fontweight='bold', y=0.975)
    fig.savefig(FIG / 'fig3_temporal_journal.png', bbox_inches='tight')
    plt.close(fig)


# ---------------------------------------------------------------------------
# Figure 4: document characteristics & model
# ---------------------------------------------------------------------------
def fit_logit(df: pd.DataFrame):
    d = df[df['language'] == 'en'].copy()
    d['year10'] = (d['year_num'] - 2000) / 10.0
    d['log2_pages'] = np.log2(d['n_pages'].clip(lower=1))
    d['chars_k'] = d['text_chars'] / 1000.0
    X = pd.DataFrame({
        'year10': d['year10'].astype(float),
        'log2_pages': d['log2_pages'].astype(float),
        'chars_k': d['chars_k'].astype(float),
        'ocr_needed': d['ocr_needed'].astype(float),
    })
    src_dummy = pd.get_dummies(d['src_group'], prefix='src', dtype=float)
    # reference category: direct (largest acquisition route)
    for c in src_dummy.columns:
        if c == 'src_direct':
            continue
        X[c] = src_dummy[c]
    X = sm.add_constant(X)
    m = sm.Logit(d['accepted'].astype(int), X).fit(disp=False)
    tbl = m.summary2().tables[1].copy()
    tbl['OR'] = np.exp(tbl['Coef.'])
    tbl['OR_lo'] = np.exp(tbl['[0.025'])
    tbl['OR_hi'] = np.exp(tbl['0.975]'])
    return m, tbl, len(d)


def figure4(df: pd.DataFrame, stats_out: dict, logit_tbl: pd.DataFrame):
    fig = plt.figure(figsize=(21, 14))
    gs = gridspec.GridSpec(2, 2, figure=fig, hspace=0.32, wspace=0.26,
                           left=0.065, right=0.97, top=0.93, bottom=0.065)

    # (a) page bins: volume + acceptance
    ax = fig.add_subplot(gs[0, 0])
    bins = [0, 2, 4, 6, 8, 10, 12, 15, 20, 30, 10000]
    labels = ['1–2', '3–4', '5–6', '7–8', '9–10', '11–12', '13–15', '16–20', '21–30', '31+']
    df['page_bin'] = pd.cut(df['n_pages'], bins=bins, labels=labels, right=True)
    pb = df.groupby('page_bin', observed=False).agg(n=('accepted', 'size'), k=('accepted', 'sum')).reset_index()
    lo, hi = wilson_ci(pb['k'], pb['n'])
    x = np.arange(len(pb))
    ax.bar(x, pb['n'], color='#dbe4ee', width=0.68, label='文献数')
    ax.set_yscale('log')
    ax.set_ylabel('文献数（log）', color='#52606d')
    ax.set_xlabel('PDF 页数分箱')
    ax.set_xticks(x)
    ax.set_xticklabels(pb['page_bin'].astype(str), rotation=0)
    ax.set_title('(a) 页数分布与双头通过率', loc='left')
    ax2 = ax.twinx()
    rate = pb['k'] / pb['n'] * 100
    ax2.errorbar(x, rate, yerr=[rate - lo * 100, hi * 100 - rate], color=C_ACCEPT, marker='o', markersize=5,
                 linewidth=2, capsize=3, label='双头通过率')
    ax2.set_ylabel('双头通过率（%）', color=C_ACCEPT)
    ax2.set_ylim(0, 100)
    ax2.tick_params(axis='y', colors=C_ACCEPT)
    ax2.grid(False)
    for i, row in pb.iterrows():
        ax.text(i, row['n'] * 1.18, f'{int(row["n"]):,}', ha='center', fontsize=7.5, color='#52606d')
    lines1, labels1 = ax.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax.legend(lines1 + lines2, labels1 + labels2, fontsize=8, frameon=False, loc='upper right')
    style_spines(ax)
    ax.spines['top'].set_visible(False)
    ax2.spines['top'].set_visible(False)
    ax.set_axisbelow(True)

    # (b) adjusted odds ratio forest plot
    ax = fig.add_subplot(gs[0, 1])
    label_map = {
        'year10': '出版年 +10 年', 'log2_pages': '页数翻倍 (log2)', 'chars_k': '文本长度 +1,000 字符',
        'ocr_needed': 'OCR 标记（vs 无标记）', 'src_zip': '来源 zip（vs direct）',
        'src_europepmc': '来源 europepmc（vs direct）', 'src_page': '来源 page（vs direct）',
        'src_elsevier': '来源 elsevier（vs direct）', 'src_unpaywall': '来源 unpaywall（vs direct）',
        'src_proxy': '来源 proxy（vs direct）', 'src_browser-act': '来源 browser-act（vs direct）',
    }
    rows = []
    for idx, row in logit_tbl.iterrows():
        if idx == 'const':
            continue
        rows.append((label_map.get(idx, idx), row['OR'], row['OR_lo'], row['OR_hi'], row['P>|z|']))
    rows = sorted(rows, key=lambda x: x[1])
    y = np.arange(len(rows))
    for i, (lab, orv, lo, hi, pval) in enumerate(rows):
        color = C_ACCEPT if orv >= 1 else '#c53030'
        ax.plot([lo, hi], [i, i], color=color, linewidth=1.6)
        ax.plot(orv, i, 'o', color=color, markersize=6)
    ax.axvline(1.0, color='#64748b', linestyle='--', linewidth=1)
    ax.set_xscale('log')
    ax.set_yticks(y)
    ax.set_yticklabels([r[0] for r in rows], fontsize=8.5)
    ax.set_xlabel('调整后优势比 OR（95% CI，log 尺度）')
    ax.set_title('(b) 双头通过的多变量逻辑回归（英文子集）', loc='left')
    ax.set_xlim(0.035, 18)
    for i, (lab, orv, lo, hi, pval) in enumerate(rows):
        ax.text(18, i, f'{orv:.2f} ({lo:.2f}–{hi:.2f})', ha='right', va='center', fontsize=7.3, color=C_DARK)
    style_spines(ax)
    ax.grid(axis='x', alpha=0.4)
    ax.set_axisbelow(True)

    # (c) correlation heatmap
    ax = fig.add_subplot(gs[1, 0])
    corr_df = df[['accepted', 'case_score', 'variant_score', 'year_num', 'n_pages', 'text_chars', 'n_chunks']].copy()
    corr_df['accepted'] = corr_df['accepted'].astype(float)
    corr = corr_df.corr(method='pearson')
    names = ['双头通过', 'case 得分', 'variant 得分', '出版年', '页数', '文本字符数', '分块数']
    im = ax.imshow(corr.to_numpy(), cmap='RdBu_r', vmin=-1, vmax=1)
    ax.set_xticks(range(len(names)))
    ax.set_xticklabels(names, rotation=30, ha='right')
    ax.set_yticks(range(len(names)))
    ax.set_yticklabels(names)
    ax.set_title('(c) 数值变量 Pearson 相关矩阵', loc='left')
    for i in range(len(names)):
        for j in range(len(names)):
            v = corr.iloc[i, j]
            ax.text(j, i, f'{v:.2f}', ha='center', va='center', fontsize=8,
                    color='white' if abs(v) > 0.55 else C_DARK)
    cb = fig.colorbar(im, ax=ax, fraction=0.042, pad=0.03)
    cb.set_label('Pearson r', fontsize=8)
    cb.ax.tick_params(labelsize=8)
    style_spines(ax)

    # (d) acceptance heatmap: page bin x text length bin
    ax = fig.add_subplot(gs[1, 1])
    df['page_small'] = pd.cut(df['n_pages'], bins=[0, 3, 6, 9, 14, 24, 10000],
                              labels=['1–3', '4–6', '7–9', '10–14', '15–24', '25+'], right=True)
    df['char_bin'] = pd.cut(df['text_chars'], bins=[-1, 2000, 5000, 8000, 11000, 12000],
                            labels=['≤2k', '2–5k', '5–8k', '8–11k', '11–12k'], right=True)
    pv = df.pivot_table(index='page_small', columns='char_bin', values='accepted', aggfunc=['mean', 'size'],
                        observed=False)
    mat = pv['mean'].to_numpy() * 100
    nobs = pv['size'].to_numpy()
    mat_show = np.where(nobs >= 15, mat, np.nan)
    im = ax.imshow(mat_show, cmap='RdYlGn', vmin=0, vmax=100, aspect='auto')
    char_cols = pv['mean'].columns
    ax.set_xticks(range(len(char_cols)))
    ax.set_xticklabels(char_cols.astype(str))
    ax.set_yticks(range(len(pv.index)))
    ax.set_yticklabels(pv.index.astype(str))
    ax.set_xlabel('文本长度分箱（字符）')
    ax.set_ylabel('PDF 页数分箱')
    ax.set_title('(d) 页数 × 文本长度：双头通过率热图', loc='left')
    for i in range(mat.shape[0]):
        for j in range(mat.shape[1]):
            if np.isnan(mat_show[i, j]):
                ax.text(j, i, '—', ha='center', va='center', color='#94a3b8', fontsize=9)
            else:
                v = mat[i, j]
                ax.text(j, i, f'{v:.0f}%\n(n={int(nobs[i,j]):,})', ha='center', va='center', fontsize=7.4,
                        color='white' if v < 15 or v > 88 else C_DARK)
    cb = fig.colorbar(im, ax=ax, fraction=0.042, pad=0.03)
    cb.set_label('双头通过率（%）', fontsize=8)
    cb.ax.tick_params(labelsize=8)
    style_spines(ax)

    fig.suptitle('图 4  文档特征、文本质量与通过率关联', fontsize=18, fontweight='bold', y=0.975)
    fig.savefig(FIG / 'fig4_document_reliability.png', bbox_inches='tight')
    plt.close(fig)


# ---------------------------------------------------------------------------
# HTML / Markdown report
# ---------------------------------------------------------------------------
def df_to_html_table(df: pd.DataFrame, index=False, float_format=None):
    rows = []
    if index:
        header = '<th></th>' + ''.join(f'<th>{c}</th>' for c in df.columns)
    else:
        header = ''.join(f'<th>{c}</th>' for c in df.columns)
    rows.append(f'<thead><tr>{header}</tr></thead>')
    for _, row in df.iterrows():
        cells = []
        if index:
            cells.append(f'<td class="idx">{row.name}</td>')
        for v in row:
            if isinstance(v, (float, np.floating)):
                cells.append(f'<td class="num">{v:.1f}</td>' if float_format == 'int' and False else f'<td class="num">{v:.2f}</td>')
            elif isinstance(v, (int, np.integer)):
                cells.append(f'<td class="num">{int(v):,}</td>')
            else:
                cells.append(f'<td>{v}</td>')
        rows.append('<tr>' + ''.join(cells) + '</tr>')
    return '<table class="data-table">' + ''.join(rows) + '</table>'


def build_outputs(df: pd.DataFrame, stats_out: dict, dec_tbl: pd.DataFrame, decade_tbl: pd.DataFrame,
                  source_tbl: pd.DataFrame, journal_tbl: pd.DataFrame, logit_tbl: pd.DataFrame, logit_n: int,
                  chi_dec: tuple, chi_src: tuple):
    # Save tables
    save_table(dec_tbl.reset_index(), 'decision_crosstab.csv')
    save_table(decade_tbl, 'decade_summary.csv')
    save_table(source_tbl.reset_index(), 'source_summary.csv')
    save_table(journal_tbl.reset_index(), 'journal_top20.csv')
    save_table(stats_out['final_table'], 'final_decision_summary.csv')
    save_table(logit_tbl.reset_index().rename(columns={'index': 'term'}), 'logit_coefficients.csv')

    # Chinese labels for decision table
    dec_cn = dec_tbl.copy()
    dec_cn.index = [DEC_LABEL.get(x, x) for x in dec_cn.index]
    dec_cn.columns = [VAR_LABEL.get(x, x) for x in dec_cn.columns]
    dec_cn.loc['合计'] = dec_cn.sum()
    dec_cn['合计'] = dec_cn.sum(axis=1)

    decade_cn = decade_tbl.copy()
    decade_cn['年代'] = [f'{int(d)}s' for d in decade_cn['decade']]
    decade_cn['通过数'] = decade_cn['k']
    decade_cn['筛查数'] = decade_cn['n']
    decade_cn['通过率 (%)'] = (decade_cn['k'] / decade_cn['n'] * 100)
    decade_cn['95% CI 下限 (%)'] = decade_cn['ci_lo'] * 100
    decade_cn['95% CI 上限 (%)'] = decade_cn['ci_hi'] * 100
    decade_cn['case 阳性率 (%)'] = decade_cn['case_rate'] * 100
    decade_cn['variant 阳性率 (%)'] = decade_cn['var_rate'] * 100
    decade_cn = decade_cn[['年代', '筛查数', '通过数', '通过率 (%)', '95% CI 下限 (%)', '95% CI 上限 (%)', 'case 阳性率 (%)', 'variant 阳性率 (%)']]

    source_cn = source_tbl.copy()
    source_cn['获取来源'] = [{'direct': 'direct（DOI 直链）', 'page': 'page（出版社页面）', 'europepmc': 'europepmc OA',
                              'zip': 'zip（打包语料）', 'elsevier': 'elsevier CDP', 'unpaywall': 'unpaywall',
                              'proxy': 'proxy', 'browser-act': 'browser-act'}.get(x, x) for x in source_cn.index]
    source_cn['筛查数'] = source_cn['n']
    source_cn['通过数'] = source_cn['k']
    source_cn['通过率 (%)'] = source_cn['rate'] * 100
    source_cn = source_cn[['获取来源', '筛查数', '通过数', '通过率 (%)']]

    j_cn = journal_tbl.reset_index().copy()
    j_cn['通过率 (%)'] = j_cn['rate'] * 100
    j_cn['筛查数'] = j_cn['n']
    j_cn['通过数'] = j_cn['k']
    j_cn = j_cn[['journal', '筛查数', '通过数', '通过率 (%)']].rename(columns={'journal': '期刊'})

    # logit table
    lgt = logit_tbl.copy()
    lgt_rows = []
    label_map = {
        'year10': '出版年每 +10 年', 'log2_pages': '页数翻倍（log2）', 'chars_k': '文本长度每 +1,000 字符',
        'ocr_needed': 'OCR 标记（相对无标记）', 'src_zip': '来源 zip（相对 direct）',
        'src_europepmc': '来源 europepmc（相对 direct）', 'src_page': '来源 page（相对 direct）',
        'src_elsevier': '来源 elsevier（相对 direct）', 'src_unpaywall': '来源 unpaywall（相对 direct）',
        'src_proxy': '来源 proxy（相对 direct）', 'src_browser-act': '来源 browser-act（相对 direct）',
    }
    for idx, row in lgt.iterrows():
        if idx == 'const':
            continue
        lgt_rows.append({
            '变量': label_map.get(idx, idx),
            'OR（95% CI）': f"{row['OR']:.2f}（{row['OR_lo']:.2f}–{row['OR_hi']:.2f}）",
            'P 值': '<0.001' if row['P>|z|'] < 0.001 else f"{row['P>|z|']:.3f}",
        })
    lgt_html = df_to_html_table(pd.DataFrame(lgt_rows))

    kpis = f"""
    <div class="kpi-grid">
      <div class="kpi"><div class="kpi-label">唯一 PMID 筛查完成</div><div class="kpi-value">{stats_out['total']:,}</div><div class="kpi-sub">缺失 0 · 重复 0 · 提取错误 {stats_out['extract_errors']}</div></div>
      <div class="kpi"><div class="kpi-label">双头严格保留</div><div class="kpi-value">{stats_out['accepted']:,}<span class="kpi-pct">{stats_out['accepted_rate']:.1%}</span></div><div class="kpi-sub">case 阳性 且 variant 阳性</div></div>
      <div class="kpi"><div class="kpi-label">操作保留（含 fail-open）</div><div class="kpi-value">{stats_out['retained']:,}<span class="kpi-pct">{stats_out['retained_rate']:.1%}</span></div><div class="kpi-sub">+{stats_out['failopen_only']:,} 篇无文本层保留</div></div>
      <div class="kpi"><div class="kpi-label">头部阳性率</div><div class="kpi-value">{stats_out['case_positive_rate']:.1%}<span class="kpi-pct">case</span></div><div class="kpi-sub">variant 头：{stats_out['variant_positive_rate']:.1%}; variant 单独阳性会多保留 {stats_out['variant_only_extra']:,} 篇</div></div>
      <div class="kpi"><div class="kpi-label">文本不可用 / OCR 标记</div><div class="kpi-value">{stats_out['text_unavailable']:,}<span class="kpi-pct">OCR {stats_out['ocr_needed']:,}</span></div><div class="kpi-sub">占筛查量 {stats_out['text_unavailable_rate']:.2%}; fail-open {stats_out['failopen_only']:,}</div></div>
    </div>
    """

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Variant-case DORA 文献筛选数据分析报告</title>
<style>
:root {{ --ink:#17212b; --muted:#52606d; --line:#d9e2ec; --accent:#0f8b8d; --bg:#f7fafc; }}
* {{ box-sizing: border-box; }}
body {{ margin:0; padding:0; background:linear-gradient(180deg,#eef6f7 0,#f8fafc 420px); color:var(--ink);
  font-family:"Noto Sans CJK SC","PingFang SC","Microsoft YaHei",system-ui,-apple-system,sans-serif; line-height:1.72; }}
.wrap {{ max-width:1280px; margin:0 auto; padding:36px 38px 70px; }}
header.hero {{ background:linear-gradient(120deg,#0b3c49 0%,#0f6b70 55%,#15938f 100%); color:#fff; border-radius:20px;
  padding:38px 44px; box-shadow:0 18px 45px rgba(11,60,73,.22); }}
.hero h1 {{ margin:0 0 10px; font-size:34px; line-height:1.3; letter-spacing:.3px; }}
.hero .sub {{ font-size:15px; opacity:.9; max-width:960px; }}
.hero .meta {{ display:flex; flex-wrap:wrap; gap:10px; margin-top:20px; }}
.pill {{ background:rgba(255,255,255,.14); border:1px solid rgba(255,255,255,.26); border-radius:999px; padding:5px 13px; font-size:12.5px; }}
h2 {{ font-size:23px; margin:42px 0 12px; padding-left:12px; border-left:5px solid var(--accent); }}
h3 {{ font-size:17px; margin:26px 0 8px; color:#123c46; }}
p {{ margin:9px 0; }}
.note {{ color:var(--muted); font-size:13px; }}
.kpi-grid {{ display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); gap:14px; margin:26px 0 8px; }}
.kpi {{ background:#fff; border:1px solid var(--line); border-radius:14px; padding:16px 16px 14px; box-shadow:0 6px 18px rgba(15,23,42,.05); }}
.kpi-label {{ font-size:12.5px; color:var(--muted); }}
.kpi-value {{ font-size:27px; font-weight:800; color:#0b4a52; margin:5px 0 4px; letter-spacing:-.5px; }}
.kpi-pct {{ font-size:12px; font-weight:700; color:var(--accent); margin-left:8px; background:#e6f6f4; border-radius:999px; padding:3px 8px; vertical-align:middle; }}
.kpi-sub {{ font-size:11.5px; color:var(--muted); line-height:1.45; }}
.card {{ background:#fff; border:1px solid var(--line); border-radius:16px; padding:20px 24px; margin:18px 0; box-shadow:0 8px 24px rgba(15,23,42,.045); }}
.figure-card {{ background:#fff; border:1px solid var(--line); border-radius:16px; padding:16px 18px 18px; margin:18px 0 26px; box-shadow:0 10px 28px rgba(15,23,42,.055); }}
.figure-card img {{ width:100%; height:auto; display:block; border-radius:10px; }}
.fig-cap {{ margin-top:10px; font-size:13px; color:var(--muted); }}
.fig-cap b {{ color:var(--ink); }}
table.data-table {{ width:100%; border-collapse:collapse; margin:12px 0 8px; font-size:13px; background:#fff; }}
table.data-table th {{ background:#0b4a52; color:#fff; text-align:left; padding:9px 10px; font-weight:600; }}
table.data-table td {{ padding:8px 10px; border-bottom:1px solid #e7eef5; vertical-align:top; }}
table.data-table tr:nth-child(even) td {{ background:#f8fbfd; }}
table.data-table td.num {{ text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }}
table.data-table td.idx {{ font-weight:600; color:#123c46; }}
.grid-2 {{ display:grid; grid-template-columns:1fr 1fr; gap:20px; }}
.callout {{ background:#eef8f7; border:1px solid #bfe5e2; border-left:5px solid var(--accent); border-radius:12px; padding:14px 18px; margin:14px 0; }}
.callout.warn {{ background:#fff8e8; border-color:#f0d6a3; border-left-color:#d99a2b; }}
.tag {{ display:inline-block; background:#e6f6f4; color:#0b5c61; border-radius:6px; padding:1px 7px; font-size:12px; font-weight:600; }}
ul {{ padding-left:22px; }} li {{ margin:5px 0; }}
.footer {{ margin-top:44px; color:var(--muted); font-size:12px; text-align:center; }}
code {{ background:#eef2f6; border-radius:4px; padding:1px 5px; font-size:12.5px; }}
@media (max-width:900px) {{ .kpi-grid {{ grid-template-columns:1fr 1fr; }} .grid-2 {{ grid-template-columns:1fr; }} .wrap {{ padding:18px; }} }}
</style>
</head>
<body>
<div class="wrap">
<header class="hero">
  <h1>Variant-case DORA 文献筛选数据分析报告</h1>
  <div class="sub">对 31,229 篇围产/遗传领域 PDF 文献运行 <b>lanshi/variant-case-dora</b> 双头分类器（case 头 × variant 头），评估保留规模、阈值行为、时间/来源/期刊结构、文档特征与筛选可靠性。</div>
  <div class="meta">
    <span class="pill">数据截止：2026-12-18</span>
    <span class="pill">模型：lanshi/variant-case-dora</span>
    <span class="pill">双头规则：case == "case" AND variant == "variant"</span>
    <span class="pill">分析脚本：reports/variant_case_dora_screening_20261218/analysis.py</span>
  </div>
</header>

{kpis}

<h2>摘要</h2>
<div class="card">
<p>本次筛查覆盖索引中全部 <b>{stats_out['total']:,}</b> 个唯一 PMID（缺失 0、重复 0、JSONL 解析错误 0、PDF 提取错误 {stats_out['extract_errors']}），其中英文 {stats_out['en_n']:,} 篇、中文 {stats_out['zh_n']:,} 篇。按部署阈值与双头联合规则，严格保留 <b>{stats_out['accepted']:,}</b> 篇（{stats_out['accepted_rate']:.1%}）；按生产语义对无文本层文献 fail-open 后再增加 {stats_out['failopen_only']:,} 篇，操作保留共 <b>{stats_out['retained']:,}</b> 篇（{stats_out['retained_rate']:.1%}）。</p>
<p>两个头并非对称：case 头阳性 {stats_out['case_positive']:,} 篇（{stats_out['case_positive_rate']:.1%}），variant 头阳性 {stats_out['variant_positive']:,} 篇（{stats_out['variant_positive_rate']:.1%}）。若只看 variant 头，会保留比联合规则多 <b>{stats_out['variant_only_extra']:,}</b> 篇非病例/病例边界文献；case 头把最终通过率从 {stats_out['variant_positive_rate']:.1%} 压到 {stats_out['accepted_rate']:.1%}，是联合判据的主要节制阀。</p>
<p>结构上，获取来源差异极大（<span class="tag">Cramér's V = {stats_out['chi_src'][3]:.2f}</span>）：<code>zip</code> 打包语料通过率 {stats_out['zip_rate']:.1%}，而 DOI 直链（direct）只有 {stats_out['direct_rate']:.1%}；期刊与年代差异较小但显著（年代 Cramér's V = {stats_out['chi_dec'][3]:.2f}）。文档页数是强负相关特征：页数翻倍对应调整后 OR {stats_out['logit_or_pages']:.3f}（95% CI {stats_out['logit_pages_lo']:.3f}–{stats_out['logit_pages_hi']:.3f}）。</p>
<div class="callout warn"><b>解释边界：</b>本报告没有人工金标准标注，所有“通过率”均指模型双头判定结果，不代表真实病例/变异文献比例；同时不同来源的语料构成不同（如 zip 语料可能经过预筛选），来源间差异不能解释为模型性能差异。</div>
</div>

<h2>1. 数据与方法</h2>
<div class="card">
<p><b>数据来源：</b><code>downloads/index.csv</code>（31,230 行，按 PMID 去重后 31,229 条）与 <code>downloads/screening_variant_case_dora/results.jsonl</code>（31,229 条筛查结果）。PDF 目录实际有 31,239 个 PDF，其中 10 个未出现在索引中，按索引口径不纳入本次统计。</p>
<p><b>模型流程：</b>每篇 PDF 抽取前 8 页、最多 12,000 字符，按 PubMedBERT 编码器分块（最多 12 块，保留前 2 块），LoRA/DoRA 双任务头输出校准得分；英文阈值 case={stats_out['th_case_en']:.3f}、variant={stats_out['th_var_en']:.3f}，中文阈值 case={stats_out['th_case_zh']:.3f}、variant={stats_out['th_var_zh']:.3f}；review margin 分别为 0.05 / 0.10。最终 tag 为 <code>case_variant</code> 才严格保留；无文本层（{stats_out['text_unavailable']:,} 篇）在操作口径下 fail-open 保留。</p>
<table class="data-table">
<thead><tr><th>环节</th><th>规则</th><th>结果</th></tr></thead>
<tbody>
<tr><td>总筛查</td><td>索引唯一 PMID，全部结果可解析</td><td>{stats_out['total']:,}</td></tr>
<tr><td>case 头</td><td>得分 ≥ 阈值 → case；阈值−margin ≤ 得分 &lt; 阈值 → 复核带；其余非病例</td><td>case {stats_out['case_positive']:,} · 复核带 {stats_out['case_review_n']:,} · 非病例 {stats_out['noncase_n']:,}</td></tr>
<tr><td>variant 头</td><td>得分 ≥ 阈值 → variant；阈值−margin ≤ 得分 &lt; 阈值 → 复核带；其余无变异</td><td>variant {stats_out['variant_positive']:,} · 复核带 {stats_out['variant_review_n']:,} · 无变异 {stats_out['novariant_n']:,}</td></tr>
<tr><td>严格保留</td><td>case 阳性 且 variant 阳性</td><td>{stats_out['accepted']:,}（{stats_out['accepted_rate']:.1%}）</td></tr>
<tr><td>操作保留</td><td>严格保留 + 无文本层 fail-open</td><td>{stats_out['retained']:,}（{stats_out['retained_rate']:.1%}）</td></tr>
</tbody>
</table>
</div>

<h2>2. 总体筛选结果</h2>
<div class="figure-card">
  <img src="figures/fig1_overview.png" alt="Figure 1 overview">
  <div class="fig-cap"><b>图 1</b> 筛选漏斗、双头决策交叉矩阵、来源通过率、年度体量与头部阳性率、文本可用性与处置。左下子图 d 将 2027 年的 1 条记录并入 2026 年显示；子图 e 使用 log 横轴以同时显示 3 万余篇与 122 篇量级。</div>
</div>
<div class="grid-2">
<div class="card">
<h3>2.1 决策交叉矩阵</h3>
{df_to_html_table(dec_cn, index=True, float_format='int')}
<p class="note">注：case 复核带为得分位于 [阈值−0.05, 阈值) 的文献（标签 insufficient）；variant 复核带为 [阈值−0.10, 阈值)（标签 variant_review）。</p>
</div>
<div class="card">
<h3>2.2 关键读数</h3>
<ul>
<li>双头严格保留 <b>{stats_out['accepted']:,}</b> 篇（{stats_out['accepted_rate']:.1%}），其中英文 {stats_out['accepted_en']:,} 篇、中文 {stats_out['accepted_zh']:,} 篇。</li>
<li>case 阳性但 variant 未达到阳性阈值仅 <b>{stats_out['case_positive_not_accepted']:,}</b> 篇（全部位于 variant 复核带）；说明 case 头阳性与 variant 头阳性高度一致。</li>
<li>非病例但 variant 阳性或复核的文献合计 <b>{stats_out['noncase_var_or_review']:,}</b> 篇，是 case 头拦截的主要对象。</li>
<li>文本不可用 {stats_out['text_unavailable']:,} 篇（{stats_out['text_unavailable_rate']:.2%}），其中 {stats_out['unavail_accepted']} 篇仍双头通过，{stats_out['failopen_only']:,} 篇按 fail-open 保留；OCR 标记 {stats_out['ocr_needed']:,} 篇，未造成提取错误。</li>
<li>中文样本量仅 {stats_out['zh_n']} 篇，所有中文结论需谨慎；中文阈值下 case/variant 阳性分别为 {stats_out['zh_case_pos']} / {stats_out['zh_var_pos']}，双头保留 {stats_out['accepted_zh']} 篇。</li>
</ul>
</div>
</div>

<h2>3. 双头决策空间与阈值敏感性</h2>
<div class="figure-card">
  <img src="figures/fig2_decision_landscape.png" alt="Figure 2 decision landscape">
  <div class="fig-cap"><b>图 2</b> (a) 双头得分联合分布与边际直方图，虚线为英文阈值、点线为复核带下界；(b) 固定英文分数、扫描两个头阈值时的双头通过率等值面；(c) / (d) 两个头的得分分布与复核带；(e) 固定另一头当前阈值时，单独扫描 case 或 variant 阈值的阳性率曲线。</div>
</div>
<div class="card">
<p><b>得分高度耦合：</b>case_score 与 variant_score 的 Pearson r = <b>{stats_out['score_corr']:.3f}</b>，呈双峰结构：大量文献集中在低分段（双头阴性），高分段对应病例报告/变异报告核心区。阈值切分后，真正落在复核带的文献总数为 case {stats_out['case_review_n']:,} 篇、variant {stats_out['variant_review_n']:,} 篇，其中双头均在复核带仅 {stats_out['both_review_n']} 篇。</p>
<p><b>阈值敏感性：</b>在图 2(b) 的阈值平面上，当前工作点（case 0.877 × variant 0.687）位于陡坡边缘：case 阈值继续上调至 0.90 会快速压缩通过率，而 variant 阈值在 0.65–0.75 区间内相对平坦。图 2(e) 显示，单独扫描 variant 阈值对最终通过率的影响比扫描 case 阈值更敏感，因为 case 阳性集合已经过滤掉大部分非病例；若病例召回优先，可考虑下调 case 阈值并同步人工复核复核带，而不是放宽 variant 头。</p>
<div class="callout">从操作角度，建议默认保持当前阈值，但将 <b>{stats_out['case_positive_not_accepted']} 篇 case 阳性 + variant_review</b> 与 <b>{stats_out['failopen_only']:,} 篇无文本层 fail-open</b> 单独送人工复核；其余高置信阴性无需优先人工审核。</div>
</div>

<h2>4. 时间趋势、来源与期刊结构</h2>
<div class="figure-card">
  <img src="figures/fig3_temporal_journal.png" alt="Figure 3 temporal and journal structure">
  <div class="fig-cap"><b>图 3</b> (a) 1980–2026 年度筛选结局堆叠构成与双头通过率曲线；(b) 分年代通过率与 95% Wilson 置信区间（附 case/variant 单头阳性率）；(c) 筛查量 Top 20 期刊的体量与通过率；(d) Top 12 期刊 × 时期的通过率热图（单元格为通过率与样本量 n）。</div>
</div>
<div class="grid-2">
<div class="card">
<h3>4.1 年代差异</h3>
{df_to_html_table(decade_cn, float_format='float')}
<p class="note">年代与通过率关联显著（χ² = {chi_dec[0]:.1f}, df = {chi_dec[2]}, p &lt; 0.001, Cramér's V = {chi_dec[3]:.3f}）。1960s 最低（{stats_out['dec1960_rate']:.1%}），2000s 最高（{stats_out['dec2000_rate']:.1%}）；2010s 回落至 {stats_out['dec2010_rate']:.1%}，2020s 回升至 {stats_out['dec2020_rate']:.1%}。差异可能来自语料构成（期刊、来源、下载批次）而非模型漂移。</p>
</div>
<div class="card">
<h3>4.2 来源与期刊</h3>
{df_to_html_table(source_cn, index=False, float_format='float')}
<p class="note">来源与通过率强关联（χ² = {chi_src[0]:.1f}, df = {chi_src[2]}, p &lt; 0.001, Cramér's V = {chi_src[3]:.3f}）。<b>zip 打包语料通过率 {stats_out['zip_rate']:.1%}</b>，远高于其他来源，提示其可能经过预筛选或主题更集中；<code>zip</code> 的通过率优势不应外推到新下载文献。</p>
</div>
</div>
<div class="card">
<h3>4.3 期刊 Top 20</h3>
{df_to_html_table(j_cn, float_format='float')}
<p class="note">高体量期刊中，<i>Prenat Diagn</i>（n={stats_out['prenat_n']:,}，通过率 {stats_out['prenat_rate']:.1%}）与 <i>Ultrasound Obstet Gynecol</i>（n={stats_out['uog_n']:,}，{stats_out['uog_rate']:.1%}）贡献最多文献但通过率低于均值；<i>Cureus</i>、<i>BMJ Case Rep</i>、<i>Taiwan J Obstet Gynecol</i> 等病例报告型期刊通过率更高。提示语料主体是胎儿医学/产前诊断，病例报告密度决定通过率。</p>
</div>

<h2>5. 文档特征、文本质量与通过率关联</h2>
<div class="figure-card">
  <img src="figures/fig4_document_reliability.png" alt="Figure 4 document characteristics and model">
  <div class="fig-cap"><b>图 4</b> (a) 页数分箱的文献量与双头通过率；(b) 英文子集双头通过的多变量逻辑回归调整 OR（参考来源：direct）；(c) 数值变量 Pearson 相关矩阵；(d) 页数 × 文本长度通过率热图（n&lt;15 的单元格以“—”隐藏）。</div>
</div>
<div class="grid-2">
<div class="card">
<h3>5.1 文档级特征</h3>
<ul>
<li>页数与通过率显著负相关（Pearson r = <b>{stats_out['pages_corr']:.3f}</b>）：1–2 页文献通过率 {stats_out['rate_p1_2']:.1%}，21–30 页降至 {stats_out['rate_p21_30']:.1%}，31+ 页为 {stats_out['rate_p31']:.1%}；长篇文献多为综述/指南，case 头识别率低。</li>
<li>文本字符数通常达到 12,000 上限；在回归中，文本长度每增加 1,000 字符与通过率正相关（OR {stats_out['or_chars']:.2f}），反映病例报告方法/结果段落更完整。</li>
<li>OCR 标记在回归中不显著（OR {stats_out['or_ocr']:.2f}, p = {stats_out['p_ocr']:.2f}），且提取错误为 0；扫描件风险主要体现为无文本层 fail-open（{stats_out['failopen_only']:,} 篇）。</li>
</ul>
</div>
<div class="card">
<h3>5.2 多变量逻辑回归</h3>
<p class="note">因变量：双头通过；样本：英文子集 n = {logit_n:,}；伪 R² = {stats_out['pseudo_r2']:.3f}。连续变量按报告单位解释，来源以 direct 为参照。</p>
{lgt_html}
</div>
</div>

<h2>6. 结论、局限与建议</h2>
<div class="card">
<h3>结论</h3>
<ul>
<li><b>规模：</b>31,229 篇全部完成筛查，严格保留 13,279 篇（42.5%），按无文本层 fail-open 操作口径保留 13,401 篇（42.9%）；17,828 篇被拒。</li>
<li><b>case 头有效：</b>variant 头单独阳性 18,553 篇（59.4%），联合 case 头后减少 5,274 篇非病例/边界文献，且 case 阳性中仅 6 篇被 variant 复核带拦住。</li>
<li><b>结构偏差显著：</b>获取来源解释力最强（Cramér's V {stats_out['chi_src'][3]:.2f}），zip 语料与其它来源不可比；年代和期刊也有显著但较弱的差异。</li>
<li><b>文档长度是强信号：</b>页数翻倍对应调整后 OR {stats_out['logit_or_pages']:.3f}，提示长综述/指南被 case 头系统性过滤，符合任务设计。</li>
</ul>
<h3>局限</h3>
<ul>
<li>无人工金标准，无法估计 precision / recall / F1；所有比例均为模型判定分布而非真实患病率。</li>
<li>不同获取来源的语料构成不均衡（zip 占 {stats_out['zip_share']:.1%} 但通过率 {stats_out['zip_rate']:.1%}），合并统计量受来源混合影响；跨来源比较需分层报告。</li>
<li>中文样本仅 {stats_out['zh_n']} 篇，中文阈值（case {stats_out['th_case_zh']:.3f} / variant {stats_out['th_var_zh']:.3f}）的稳定性无法在本数据上充分验证。</li>
<li>文本抽取上限为前 8 页 / 12,000 字符；长文仅头部可见，可能低估后部病例信息。</li>
<li>PDF 目录中 10 个未索引文件不在本次分母内；若需全目录口径需单独补筛并重新汇总。</li>
</ul>
<h3>建议</h3>
<ul>
<li><b>保留清单使用：</b>下游优先使用 <code>retained_failopen.csv</code>（13,401 条）以贴合生产 fail-open 语义；若需高精度子集用 <code>accepted.csv</code>（13,279 条）。</li>
<li><b>人工复核优先级：</b>先看 <code>review.csv</code> 中 6 篇 case 阳性 + variant 复核带，再看 122 篇无文本层 fail-open；其余高置信阴性可批量跳过。</li>
<li><b>来源分层监控：</b>后续新增文献按来源分别报告通过率，尤其不要把 zip 语料的高通过率当作新下载批次的预期；如发现新来源通过率异常，先核查语料构成再调阈值。</li>
<li><b>阈值治理：</b>若需要提升病例召回，优先小幅下调 case 阈值并扩大复核带人工审核，而不是放宽 variant 阈值；阈值变更后应重新跑本报告并保留版本号。</li>
</ul>
</div>

<div class="footer">
  报告生成：2026-12-18 · 数据：downloads/screening_variant_case_dora/results.jsonl · 模型：lanshi/variant-case-dora · 代码：analysis.py
</div>
</div>
</body>
</html>
"""
    (OUT / 'report.html').write_text(html, encoding='utf-8')

    md = f"""# Variant-case DORA 文献筛选数据分析报告

> 数据截止：2026-12-18 ｜ 模型：lanshi/variant-case-dora ｜ 双头规则：case == "case" AND variant == "variant"

## 摘要

- 完整筛查 **{stats_out['total']:,}** 个唯一 PMID（缺失 0、重复 0、提取错误 {stats_out['extract_errors']}；英文 {stats_out['en_n']:,}，中文 {stats_out['zh_n']:,}）。
- **严格保留 {stats_out['accepted']:,} 篇（{stats_out['accepted_rate']:.1%}）**；按无文本层 fail-open 语义操作保留 **{stats_out['retained']:,} 篇（{stats_out['retained_rate']:.1%}）**；拒绝 {stats_out['rejected']:,} 篇。
- case 头阳性 {stats_out['case_positive']:,} 篇（{stats_out['case_positive_rate']:.1%}），variant 头阳性 {stats_out['variant_positive']:,} 篇（{stats_out['variant_positive_rate']:.1%}）；只看 variant 头会比联合规则多留 {stats_out['variant_only_extra']:,} 篇。
- 来源差异最大（Cramér's V = {stats_out['chi_src'][3]:.2f}）：zip 语料通过率 {stats_out['zip_rate']:.1%}，DOI 直链 direct {stats_out['direct_rate']:.1%}；年代差异较小但显著（V = {stats_out['chi_dec'][3]:.2f}）。
- 无人工金标准：报告中的“通过率”均为模型判定比例，不代表真实病例/变异患病率。

## 图表

### 图 1 总览
![图 1](figures/fig1_overview.png)

### 图 2 双头决策空间与阈值敏感性
![图 2](figures/fig2_decision_landscape.png)

### 图 3 时间趋势、来源与期刊结构
![图 3](figures/fig3_temporal_journal.png)

### 图 4 文档特征与筛选可靠性
![图 4](figures/fig4_document_reliability.png)

## 关键表格

### 双头决策交叉矩阵
{df_to_html_table(dec_cn, index=True, float_format='int')}

### 分年代通过率
{df_to_html_table(decade_cn, float_format='float')}

### 获取来源通过率
{df_to_html_table(source_cn, index=False, float_format='float')}

### 多变量逻辑回归（英文子集，n={logit_n:,}，伪 R²={stats_out['pseudo_r2']:.3f}）
{lgt_html}

## 结论与建议

- 严格保留 13,279 条（`accepted.csv`）；操作保留 13,401 条（`retained_failopen.csv`）。
- 优先人工复核 `review.csv`（6 条 case 阳性 + variant 复核带）及 122 条无文本层 fail-open。
- 跨来源比较需分层；不要把 zip 语料的 {stats_out['zip_rate']:.1%} 通过率外推到新下载批次。
- 限制：无金标准；中文仅 63 篇；抽取仅前 8 页/12,000 字符；10 个未索引 PDF 未纳入。

详见 `report.html`、`figures/`、`tables/`。
"""
    (OUT / 'report.md').write_text(md, encoding='utf-8')


def main():
    df = load_data()
    total = len(df)
    accepted_mask = df['accepted'].astype(bool)
    accepted = int(accepted_mask.sum())
    text_unavail = df['screening_text_unavailable'].astype(bool)
    unavail_n = int(text_unavail.sum())
    unavail_accepted = int((accepted_mask & text_unavail).sum())
    failopen_only = unavail_n - unavail_accepted
    retained = accepted + failopen_only
    case_pos = df['case_decision'].eq('case')
    var_pos = df['variant_decision'].eq('variant')
    case_positive = int(case_pos.sum())
    variant_positive = int(var_pos.sum())

    # basic stats
    en = df[df['language'] == 'en']
    zh = df[df['language'] == 'zh']
    stats_out = {
        'total': total,
        'accepted': accepted,
        'accepted_rate': accepted / total,
        'retained': retained,
        'retained_rate': retained / total,
        'rejected': total - retained,
        'text_unavailable': unavail_n,
        'text_unavailable_rate': unavail_n / total,
        'ocr_needed': int(df['ocr_needed'].sum()),
        'extract_errors': int((df['extract_error'].fillna('') != '').sum()),
        'case_positive': case_positive,
        'case_positive_rate': case_positive / total,
        'case_not_positive': total - case_positive,
        'noncase_n': int(df['case_decision'].eq('non-case').sum()),
        'case_review_n': int(df['case_decision'].eq('insufficient').sum()),
        'variant_positive': variant_positive,
        'variant_positive_rate': variant_positive / total,
        'variant_review_n': int(df['variant_decision'].eq('variant_review').sum()),
        'novariant_n': int(df['variant_decision'].eq('no_variant').sum()),
        'case_positive_not_accepted': int((case_pos & ~accepted_mask).sum()),
        'variant_only_extra': int((var_pos & ~accepted_mask).sum()),
        'noncase_var_or_review': int((df['case_decision'].eq('non-case') & df['variant_decision'].isin(['variant', 'variant_review'])).sum()),
        'both_review_n': int((df['case_decision'].eq('insufficient') & df['variant_decision'].eq('variant_review')).sum()),
        'unavail_accepted': unavail_accepted,
        'failopen_only': failopen_only,
        'en_n': len(en), 'zh_n': len(zh),
        'accepted_en': int(accepted_mask[df['language'] == 'en'].sum()),
        'accepted_zh': int(accepted_mask[df['language'] == 'zh'].sum()),
        'zh_case_pos': int(case_pos[df['language'] == 'zh'].sum()),
        'zh_var_pos': int(var_pos[df['language'] == 'zh'].sum()),
        'th_case_en': 0.877, 'th_var_en': 0.687, 'th_case_zh': 0.823, 'th_var_zh': 0.935,
        'score_corr': df['case_score'].corr(df['variant_score']),
        'pages_corr': df['n_pages'].corr(accepted_mask.astype(float)),
    }

    # final decision table
    final_counts = df['final'].value_counts()
    final_table = pd.DataFrame({
        'final': final_counts.index,
        'n': final_counts.values,
        'share': final_counts.values / total,
    })
    final_table['label'] = final_table['final'].map({k: v[0] for k, v in FINAL_GROUP.items()}).fillna(final_table['final'])
    final_table = final_table.sort_values('n', ascending=False)[['final', 'label', 'n', 'share']]
    stats_out['final_table'] = final_table

    # crosstab
    dec_tbl = pd.crosstab(df['case_decision'], df['variant_decision']).reindex(index=DEC_ORDER, columns=VAR_ORDER, fill_value=0)

    # decade summary
    decade_tbl = df.copy()
    decade_tbl['decade'] = (decade_tbl['year_num'] // 10 * 10).astype('Int64')
    decade_tbl = decade_tbl.groupby('decade').agg(
        n=('accepted', 'size'), k=('accepted', 'sum'),
        case=('case_decision', lambda s: (s == 'case').sum()),
        var=('variant_decision', lambda s: (s == 'variant').sum()),
    ).reset_index()
    decade_tbl['rate'] = decade_tbl['k'] / decade_tbl['n']
    decade_tbl['case_rate'] = decade_tbl['case'] / decade_tbl['n']
    decade_tbl['var_rate'] = decade_tbl['var'] / decade_tbl['n']
    lo, hi = wilson_ci(decade_tbl['k'], decade_tbl['n'])
    decade_tbl['ci_lo'] = lo
    decade_tbl['ci_hi'] = hi
    chi_dec = chi_square_summary(decade_tbl)

    # source summary
    source_tbl = df.groupby('src_group').agg(n=('accepted', 'size'), k=('accepted', 'sum'),
                                              case=('case_decision', lambda s: (s == 'case').sum()),
                                              var=('variant_decision', lambda s: (s == 'variant').sum()))
    source_tbl['rate'] = source_tbl['k'] / source_tbl['n']
    chi_src = chi_square_summary(source_tbl)
    stats_out['chi_dec'] = chi_dec
    stats_out['chi_src'] = chi_src
    stats_out['zip_rate'] = float(source_tbl.loc['zip', 'rate']) if 'zip' in source_tbl.index else float('nan')
    stats_out['direct_rate'] = float(source_tbl.loc['direct', 'rate']) if 'direct' in source_tbl.index else float('nan')
    stats_out['zip_share'] = float(source_tbl.loc['zip', 'n'] / total) if 'zip' in source_tbl.index else 0.0
    for d in [1960, 1970, 1980, 1990, 2000, 2010, 2020]:
        row = decade_tbl[decade_tbl['decade'] == d]
        if len(row):
            stats_out[f'dec{d}_rate'] = float(row['rate'].iloc[0])

    # journals
    journal_tbl = df.groupby('journal').agg(n=('accepted', 'size'), k=('accepted', 'sum')).sort_values('n', ascending=False).head(20)
    journal_tbl['rate'] = journal_tbl['k'] / journal_tbl['n']
    prenat = journal_tbl.loc['Prenat Diagn'] if 'Prenat Diagn' in journal_tbl.index else None
    uog = journal_tbl.loc['Ultrasound Obstet Gynecol'] if 'Ultrasound Obstet Gynecol' in journal_tbl.index else None
    stats_out['prenat_n'] = int(prenat['n']) if prenat is not None else 0
    stats_out['prenat_rate'] = float(prenat['rate']) if prenat is not None else float('nan')
    stats_out['uog_n'] = int(uog['n']) if uog is not None else 0
    stats_out['uog_rate'] = float(uog['rate']) if uog is not None else float('nan')

    # page bins for stats
    bins = [0, 2, 4, 6, 8, 10, 12, 15, 20, 30, 10000]
    labels = ['1–2', '3–4', '5–6', '7–8', '9–10', '11–12', '13–15', '16–20', '21–30', '31+']
    df['page_bin'] = pd.cut(df['n_pages'], bins=bins, labels=labels, right=True)
    pb = df.groupby('page_bin', observed=False).agg(n=('accepted', 'size'), k=('accepted', 'sum'))
    stats_out['rate_p1_2'] = float(pb.loc['1–2', 'k'] / pb.loc['1–2', 'n'])
    stats_out['rate_p21_30'] = float(pb.loc['21–30', 'k'] / pb.loc['21–30', 'n'])
    stats_out['rate_p31'] = float(pb.loc['31+', 'k'] / pb.loc['31+', 'n'])

    # logistic model
    m, lgt, logit_n = fit_logit(df)
    stats_out['pseudo_r2'] = float(m.prsquared)
    if 'log2_pages' in lgt.index:
        stats_out['logit_or_pages'] = float(lgt.loc['log2_pages', 'OR'])
        stats_out['logit_pages_lo'] = float(lgt.loc['log2_pages', 'OR_lo'])
        stats_out['logit_pages_hi'] = float(lgt.loc['log2_pages', 'OR_hi'])
    else:
        stats_out['logit_or_pages'] = stats_out['logit_pages_lo'] = stats_out['logit_pages_hi'] = float('nan')
    stats_out['or_chars'] = float(lgt.loc['chars_k', 'OR']) if 'chars_k' in lgt.index else float('nan')
    stats_out['or_ocr'] = float(lgt.loc['ocr_needed', 'OR']) if 'ocr_needed' in lgt.index else float('nan')
    stats_out['p_ocr'] = float(lgt.loc['ocr_needed', 'P>|z|']) if 'ocr_needed' in lgt.index else float('nan')

    # figures
    figure1(df, stats_out)
    figure2(df, stats_out)
    figure3(df, stats_out)
    figure4(df, stats_out, lgt)

    # outputs
    build_outputs(df, stats_out, dec_tbl, decade_tbl, source_tbl, journal_tbl, lgt, logit_n, chi_dec, chi_src)

    # persist summary numbers
    serialisable = {k: (float(v) if isinstance(v, (np.floating, np.integer)) else v)
                    for k, v in stats_out.items() if k != 'final_table'}
    serialisable['final_table'] = final_table.to_dict(orient='records')
    (OUT / 'summary_stats.json').write_text(json.dumps(serialisable, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in serialisable.items() if k != 'final_table'}, ensure_ascii=False, indent=2))
    print('done:', OUT)


if __name__ == '__main__':
    main()
