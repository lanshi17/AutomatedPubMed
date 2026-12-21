# Variant-case DORA 文献筛选数据分析报告

> 数据截止：2026-12-18 ｜ 模型：lanshi/variant-case-dora ｜ 双头规则：case == "case" AND variant == "variant"

## 摘要

- 完整筛查 **31,229** 个唯一 PMID（缺失 0、重复 0、提取错误 0；英文 31,166，中文 63）。
- **严格保留 13,279 篇（42.5%）**；按无文本层 fail-open 语义操作保留 **13,401 篇（42.9%）**；拒绝 17,828 篇。
- case 头阳性 13,285 篇（42.5%），variant 头阳性 18,553 篇（59.4%）；只看 variant 头会比联合规则多留 5,274 篇。
- 来源差异最大（Cramér's V = 0.30）：zip 语料通过率 84.2%，DOI 直链 direct 40.3%；年代差异较小但显著（V = 0.06）。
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
<table class="data-table"><thead><tr><th></th><th>variant 阳性</th><th>variant 复核带</th><th>variant 阴性</th><th>合计</th></tr></thead><tr><td class="idx">case 阳性</td><td class="num">13,279</td><td class="num">6</td><td class="num">0</td><td class="num">13,285</td></tr><tr><td class="idx">case 复核带</td><td class="num">1,730</td><td class="num">4</td><td class="num">0</td><td class="num">1,734</td></tr><tr><td class="idx">case 阴性</td><td class="num">3,544</td><td class="num">654</td><td class="num">12,012</td><td class="num">16,210</td></tr><tr><td class="idx">合计</td><td class="num">18,553</td><td class="num">664</td><td class="num">12,012</td><td class="num">31,229</td></tr></table>

### 分年代通过率
<table class="data-table"><thead><tr><th>年代</th><th>筛查数</th><th>通过数</th><th>通过率 (%)</th><th>95% CI 下限 (%)</th><th>95% CI 上限 (%)</th><th>case 阳性率 (%)</th><th>variant 阳性率 (%)</th></tr></thead><tr><td>1960s</td><td class="num">48</td><td class="num">11</td><td class="num">22.92</td><td class="num">13.31</td><td class="num">36.54</td><td class="num">22.92</td><td class="num">54.17</td></tr><tr><td>1970s</td><td class="num">353</td><td class="num">117</td><td class="num">33.14</td><td class="num">28.44</td><td class="num">38.21</td><td class="num">33.14</td><td class="num">54.11</td></tr><tr><td>1980s</td><td class="num">879</td><td class="num">327</td><td class="num">37.20</td><td class="num">34.07</td><td class="num">40.45</td><td class="num">37.20</td><td class="num">58.82</td></tr><tr><td>1990s</td><td class="num">3,402</td><td class="num">1,341</td><td class="num">39.42</td><td class="num">37.79</td><td class="num">41.07</td><td class="num">39.42</td><td class="num">59.88</td></tr><tr><td>2000s</td><td class="num">6,138</td><td class="num">2,855</td><td class="num">46.51</td><td class="num">45.27</td><td class="num">47.76</td><td class="num">46.51</td><td class="num">63.00</td></tr><tr><td>2010s</td><td class="num">9,504</td><td class="num">3,793</td><td class="num">39.91</td><td class="num">38.93</td><td class="num">40.90</td><td class="num">39.92</td><td class="num">56.12</td></tr><tr><td>2020s</td><td class="num">10,905</td><td class="num">4,835</td><td class="num">44.34</td><td class="num">43.41</td><td class="num">45.27</td><td class="num">44.38</td><td class="num">60.35</td></tr></table>

### 获取来源通过率
<table class="data-table"><thead><tr><th>获取来源</th><th>筛查数</th><th>通过数</th><th>通过率 (%)</th></tr></thead><tr><td>browser-act</td><td class="num">171</td><td class="num">129</td><td class="num">75.44</td></tr><tr><td>direct（DOI 直链）</td><td class="num">16,731</td><td class="num">6,747</td><td class="num">40.33</td></tr><tr><td>elsevier CDP</td><td class="num">1,877</td><td class="num">736</td><td class="num">39.21</td></tr><tr><td>europepmc OA</td><td class="num">2,927</td><td class="num">1,368</td><td class="num">46.74</td></tr><tr><td>page（出版社页面）</td><td class="num">6,038</td><td class="num">1,711</td><td class="num">28.34</td></tr><tr><td>proxy</td><td class="num">255</td><td class="num">55</td><td class="num">21.57</td></tr><tr><td>unpaywall</td><td class="num">333</td><td class="num">95</td><td class="num">28.53</td></tr><tr><td>zip（打包语料）</td><td class="num">2,897</td><td class="num">2,438</td><td class="num">84.16</td></tr></table>

### 多变量逻辑回归（英文子集，n=31,166，伪 R²=0.212）
<table class="data-table"><thead><tr><th>变量</th><th>OR（95% CI）</th><th>P 值</th></tr></thead><tr><td>出版年每 +10 年</td><td>1.21（1.18–1.25）</td><td><0.001</td></tr><tr><td>页数翻倍（log2）</td><td>0.19（0.18–0.20）</td><td><0.001</td></tr><tr><td>文本长度每 +1,000 字符</td><td>1.33（1.31–1.36）</td><td><0.001</td></tr><tr><td>OCR 标记（相对无标记）</td><td>0.93（0.53–1.66）</td><td>0.817</td></tr><tr><td>来源 browser-act（相对 direct）</td><td>3.49（2.39–5.08）</td><td><0.001</td></tr><tr><td>来源 elsevier（相对 direct）</td><td>0.69（0.62–0.76）</td><td><0.001</td></tr><tr><td>来源 europepmc（相对 direct）</td><td>1.37（1.25–1.50）</td><td><0.001</td></tr><tr><td>来源 page（相对 direct）</td><td>0.61（0.56–0.65）</td><td><0.001</td></tr><tr><td>来源 proxy（相对 direct）</td><td>0.37（0.27–0.50）</td><td><0.001</td></tr><tr><td>来源 unpaywall（相对 direct）</td><td>0.90（0.69–1.18）</td><td>0.457</td></tr><tr><td>来源 zip（相对 direct）</td><td>6.27（5.58–7.04）</td><td><0.001</td></tr></table>

## 结论与建议

- 严格保留 13,279 条（`accepted.csv`）；操作保留 13,401 条（`retained_failopen.csv`）。
- 优先人工复核 `review.csv`（6 条 case 阳性 + variant 复核带）及 122 条无文本层 fail-open。
- 跨来源比较需分层；不要把 zip 语料的 84.2% 通过率外推到新下载批次。
- 限制：无金标准；中文仅 63 篇；抽取仅前 8 页/12,000 字符；10 个未索引 PDF 未纳入。

详见 `report.html`、`figures/`、`tables/`。
