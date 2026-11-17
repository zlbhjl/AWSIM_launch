# 統計評価の被覆率の検証

Coverage validation of the statistical evaluation on a target with known truth. **[English version below ↓](#english)**

## 目的

95% 信頼区間は「実験全体をくり返すと、95% 以上の回で真の値を含む」という約束です。AWSIM では真の衝突確率が分からないため、
この約束が守られているかを確かめられません。そこで、真の確率・分位点・平均が式で分かる対象 `bernoulli`
([targets/bernoulli/](../../targets/bernoulli/)) で、実験全体 (標本を集める → 止めるかを判断する → 最終の区間) を 2,000 回くり返し、
結果が正しかった割合 (被覆率) を測りました。統計評価と停止判定はすべての対象で共通なので、この結果は AWSIM・PRISM・dynamics にも当てはまります。

## 方法

- 道具: `tools/validation/coverage_experiment.py`。実験で実際に使う停止判定のコードをそのまま動かし、データの保存先だけをメモリに置き換えます。
  - 経路 `iid`: IID 型の対象 (dynamics、bernoulli) と `--stopping-rule` の戦略
  - 経路 `dkw_runner`: AWSIM と PRISM の `--mode dkw` / `dkw_fixed` が使う `DKWModeRunner`
  - DKW の評価の時期 (ステージ)・区間・推定値は、どちらの経路も同じコード (`evaluation/stopping_rules.py` の `StagewiseSchedule`、
    `dkw_quantile_interval`、`empirical_quantile`) を使います。両方の経路が同じデータで同じ判断をすることをテストで確かめています。
- 評価のタイミング: 標本が 1 つ届くたびに評価します。これは CLI を `--queue-high-water 1` で動かした場合と完全に一致します (同じ seed で確認)。
  既定の CLI は `worker 数 × 4` 件ずつ発行するため、評価の回数は少なく、止めたあとに数件多く集めます。
- 真の値: 失敗確率 p、指数分布 (λ=1) の 5% 点 −ln(0.95) ≈ 0.0513、Beta(2,5) の平均 2/7。
- 判定: 区間が真の値を含むか (二項・DKW)、間違った仮説を採択しなかったか (SPRT)、相対誤差が ε 以内か (EBStop)。
- くり返し: 各条件 2,000 回。表の [ ] は被覆率そのものの 95% Clopper-Pearson 区間です。
- 実施: 2026-10-18 (コミット `d9028e8` 以降のコード)。DKW の行は、legacy の区間の端を直した後に 2026-10-19 に測り直しました
  (下の「分かったこと」4)。修正前の値も ( ) で残しています。
- 原本: 2026-10-18 の個票は `artifacts/coverage_20261018_iid_v2/`（legacy の統計モード）と `artifacts/coverage_20261018_rules/`
  （`--stopping-rule`）にあります。2026-10-19 に測り直した DKW の行の個票は残っていなかったため、2026-11-17 に同じ条件・同じ種で
  測り直し（コミット `b7d3282`、`artifacts/coverage_20261117_dkw_remeasure/`）、表の被覆率と平均の標本数がすべて一致することを
  確かめました。
- 公開している個票：この文書が引用する `artifacts/` の実行のうち、修正後のコードで取ったものの写しを
  [results/validation/](../../results/validation/) に置いています（説明は同じフォルダの README）。修正前のコードで取った実行
  （表の ( ) の値。2026-10-18 の DKW の行と、幅 0 の区間の修正前の IS-4-WIDTH の個票）は公開していません。

## 結果

### legacy の統計モード (今の既定)

| 条件 | 正しかった割合 | 平均の標本数 |
|---|---|---|
| 二項・Wilson、n=100 で 1 回だけ評価 (p=0.05) | 97.4% [96.6, 98.1] | 100 |
| 二項・Clopper-Pearson、n=100 で 1 回だけ評価 (p=0.05) | 98.7% [98.1, 99.1] | 100 |
| 二項・Wilson、標本ごとに評価し幅 0.05 で停止 (p=0.05) | 94.95% [93.9, 95.9] | 283 |
| 二項・Clopper-Pearson、同上 | 95.5% [94.5, 96.4] | 311 |
| 二項・Clopper-Pearson + `--binomial-anytime-valid` | 100% [99.8, 100] | 1,826 |
| 二項・Wilson / Clopper-Pearson、幅 0.1 で停止 (p=0.2) | 95.3% / 96.1% | 242 / 262 |
| SPRT (H0: p=0.1、H1: p=0.05、α=β=0.05)、真の p=0.1 / 0.05 | 94.95% / 96.65% | 145 / 163 |
| EBStop (Beta(2,5) の平均、相対誤差 0.1) | 100% [99.8, 100] | 3,417 |
| DKW・`DKWModeRunner` の `dkw_fixed` (n=500、1 回だけ評価) | 100% [99.8, 100] (修正前 100%) | 500 |
| DKW・`DKWModeRunner` の `dkw` (逐次、幅 0.15) | 100% [99.8, 100] (修正前 **85.9%**、端の修正のみ 100%) | 511 (修正前 272、端の修正のみ 352) |
| DKW・IID の経路の `dkw` (逐次、幅 0.15) | 100% [99.8, 100] (修正前 **82.6%**、端の修正のみ 99.9%) | 508 (修正前 158、端の修正のみ 215) |
| DKW・IID の経路の `dkw_fixed` (n=500、1 回だけ評価) | 100% [99.8, 100] (修正前は `dkw` と同じ逐次評価) | 500 |

### 探索データを再利用した場合 (`--dkw-pure-smc` なし)

短い故障時間の側に偏った探索データ 300 件 (`u_time = v²`) を先に入れておきました。

| 条件 | 正しかった割合 | 新しく集めた標本数 |
|---|---|---|
| `dkw` (逐次)、探索データを KDE の重みで再利用 | **11.7%** [10.3, 13.2] (修正前 12.6%) | 50 (修正前 0) |
| `dkw_fixed`、探索データを重みなしで混ぜる (新しい標本 500 件) | **5.0%** [4.1, 6.0] | 500 |
| `dkw` (逐次)、`--dkw-pure-smc` で探索データを無視 | 100% [99.8, 100] (修正前 85.9%) | 511 (修正前 272) |

### `--stopping-rule` の新しい統計アルゴリズム

| ルール | 正しかった割合 | 平均の標本数 |
|---|---|---|
| `binomial_ci_fixed_strict` (n=100、p=0.05) | 98.7% [98.1, 99.1] | 100 |
| `binomial_ci_sequential_anytime` (幅 0.05、p=0.05) | 100% [99.8, 100] | 2,657 |
| `binomial_ci_sequential_anytime` (幅 0.1、p=0.2) | 100% [99.8, 100] | 2,158 |
| `dkw_fixed_strict` (n=1,000) | 100% [99.8, 100] | 1,000 |
| `dkw_sequential_anytime` (幅 0.15) | 100% [99.8, 100] | 1,132 |
| `dkw_sequential_stagewise` (幅 0.15、IID の経路の `dkw` と同じ) | 100% [99.8, 100] | 508 |
| `sprt_wald`、真の p=0.1 / 0.05 | 94.95% / 96.65% | 145 / 163 |
| `ebstop_anytime` | 100% [99.8, 100] | 3,417 |

### DKW の複数指標の同時評価（`--dkw-simultaneous`、2026-11-17）

`DKWModeRunner` の `--dkw-simultaneous` は、k 個の指標を同時に評価し、各指標の区間を信頼水準 1 − δ/k（逐次ではステージ s で
1 − δ/(2^s k)）で作ります（ボンフェローニ補正）。bernoulli 対象の指数分布 Exp(1)・Beta(2,5)（互いに独立）と、t²（t と完全に従属）の
5% 点を真の値とし、すべての区間が同時に真の値を含んだ回を「正しい」とします。DKW の区間は保守的なので、被覆率だけでは補正の
有無を見分けられません。そこで各回で、使った標本から区間を別に計算し直し（被検査のコードを使わない）、δ/k で分けた区間と
一致するか（照合）と、補正しない区間と値が違うか（照合が補正の有無を見分けられるか）も記録しました（コミット `b7d3282`、
`artifacts/coverage_20261117_dkw_simultaneous/`）。

| 条件 | 全指標を同時に含んだ割合 | 区間の端の照合 | 補正しない区間との違い | 平均の標本数 |
|---|---|---|---|---|
| `dkw_fixed`、n = 2,000、独立な 2 指標 | 100% [99.8, 100] | 2,000/2,000 一致 | 全回で違う | 2,000 |
| `dkw_fixed`、n = 2,000、従属する 2 指標 | 100% [99.8, 100] | 2,000/2,000 | 全回で違う | 2,000 |
| `dkw_fixed`、n = 2,000、3 指標 | 100% [99.8, 100] | 2,000/2,000 | 全回で違う | 2,000 |
| `dkw`（逐次、幅 0.15）、独立な 2 指標 | 100% [99.8, 100] | 2,000/2,000 | 全回で違う | 578 |
| `dkw`（逐次、幅 0.15）、従属する 2 指標 | 100% [99.8, 100] | 2,000/2,000 | 全回で違う | 576 |
| `dkw`（逐次、幅 0.15）、3 指標 | 100% [99.8, 100] | 2,000/2,000 | 全回で違う | 601 |

逐次で単独の指標（511 件）より多くの標本を使うのは、各指標の水準が厳しくなり、すべての指標の幅が目標に届くまで止まらないためです。

## 分かったこと

1. **1 回だけ評価する区間、SPRT、EBStop は約束どおりです。** 1 回だけ評価する二項区間の値は、理論値
   (n=100、p=0.05 で Wilson 96.6%、Clopper-Pearson 98.3%) と一致しました。
2. **途中で止めると、被覆率が下がります。** 二項区間では約束の 95% ぎりぎりまで下がります (Wilson 94.95%)。
   標本ごとに区間を確かめ、狭くなった時点で止めるため、たまたま狭くなった区間が選ばれやすくなるからです。
   DKW も修正前は 82.6〜85.9% まで下がっていましたが、主な原因は 4 と 3 の不具合でした。
3. **(修正済み) 逐次の `dkw` は、誤り率をステージに分けていたのに、ステージの中で標本ごとに評価していました。** 評価の回数だけ
   外れる機会が増えるので、誤り率の合計 Σ δ/2^s < δ が成り立っていませんでした。現在は、ステージ s の終わり (最初の 50·s² 個の
   標本がそろった時点) に 1 回だけ、誤り率 δ/2^s で評価します。これで、どのステージで止まっても保証が成り立ちます。
   止まる時点は 50 / 200 / 450 / 800 / 1,250 個のどれかになり、標本数は約 1.45 倍 (352 → 511) に増えました。
   また IID の経路の `dkw_fixed` は、名前に反して `dkw` と同じ逐次評価だったので、`--max-samples` で 1 回だけ評価するようにしました。
4. **(修正済み) legacy の DKW の区間は、標本が少ないと狭すぎました。** DKW の帯の幅 ε = √(ln(2/δ)/(2n)) が分位点の q より
   大きいとき、下端は「取りうる最小値」まで、下側の帯が q に届かないときは上端は +∞ まで広がるべきです
   (Howard & Ramdas 2022, 式 14)。legacy は最も小さい標本・最も大きい標本の値で打ち切っていたため、n=2〜10 で
   「十分」と判定して止まり、そのときの被覆率は 10% 程度でした (外れはほぼすべて「真値 < 下端」)。
   `evaluation/dkw.py` を直した後は、逐次の `dkw` でも 99.9〜100% です。q=0.05、δ=0.05 では n ≥ 738 になるまで下端は
   最小値のままなので、幅による停止は事実上「上端が幅以下」で判定されます。
5. **探索データを混ぜると、保証はほぼなくなります。** KDE の重みでも、この偏りはほとんど直せませんでした。
   しかも探索データだけで区間が十分狭く見えるため、新しい一様な標本を 1 つも取らずに止まりました。
   外れはすべて「真値 > 上端」(偏りで区間が低すぎる) なので、4 の修正では変わりません。KDE の補正は近似です。
6. **新しいルールは、すべて約束を満たしました。** 代わりに、逐次のルールは標本数が legacy の 3〜9 倍 (二項 8〜9 倍、DKW は修正後の legacy の約 2.2 倍) になります。
   100% は保守的すぎるので、少ない標本数で保証を保つ方法 (confidence sequence など) が今後の改良の候補です。
7. **(検証の途中で見つけた不具合)** IID の経路は、標本 i の乱数を `seed + i` で作っていたため、seed が 1 つ違うだけの実験が
   ほぼ同じ標本を使っていました (100 標本中 99 標本が共通)。現在は `orchestration/seeding.py` の `derive_seed` で直してあります。

## 使い分けの目安

| 目的 | 選ぶもの |
|---|---|
| 保証が必要で、標本数を事前に決められる | `--stopping-rule binomial_ci_fixed_strict` / `dkw_fixed_strict` (標本数は n ≥ ln(2/δ)/(2ε²) で決める) |
| 保証が必要で、途中で止めたい (二項) | `--stopping-rule binomial_ci_sequential_anytime` |
| 保証が必要で、途中で止めたい (DKW) | `--mode dkw` (= `dkw_sequential_stagewise`、ステージの終わりだけ評価)。評価のたびに止められる `dkw_sequential_anytime` は標本数が約 2.2 倍 |
| 早さを優先し、近似でよい | legacy の `--mode binomial_ci` / `sprt` (被覆率は約束の境目、約 95%) |
| 探索データを使う | 保証はない。結果は経験的な参考値として扱う |

`--stopping-rule` は、現在は IID 型の対象と PRISM の固定パラメータで使えます。AWSIM の探索戦略では、まだ使えません。

## 再現

```bash
python3 -m tools.validation.coverage_experiment --list
OMP_NUM_THREADS=1 python3 -m tools.validation.coverage_experiment --reps 2000 --workers 28 \
  --output-dir artifacts/coverage
```

各条件の結果は `artifacts/coverage/summary.json`、1 回ごとの結果は `runs.csv` に保存されます。
`tests/unit/tools/test_coverage_baseline.py` は、9 条件 × 3 seed の結果が変わっていないことを確かめます。

## 制約

- 評価は標本ごとに行う場合 (最も不利な場合) で測っています。クラスターでの評価の間隔や遅れの影響は測っていません。
- クラスターでは、ワーカーが終える順に記録が届きます。早く終わる回 (AWSIM で衝突した回など) が先に判断に入らないよう、
  2026-11-01 以降、IID 型・固定パラメータ型の戦略は、標本の番号順に、欠けずにそろった部分だけで判断します
  ([statistical_modes_hardening_plan.md](../statistical_modes_hardening_plan.md))。手元で 1 件ずつ実行する場合は届く順が番号順なので、
  上の結果は変わりません。AWSIM の GP 探索のモードには、まだこの扱いを入れていません (保証は「なし」と表示されます)。
- 探索データの偏りは 1 種類 (`u_time = v²`) だけです。KDE の効き方は偏り方によって変わります。
- 対象は単純な分布です。分布の形によって、特に有限標本での被覆率は変わりえます。

## SDE の重点サンプリング（固定 N、モデル A・B）

[SDE 重点サンプリングの計画書](../sde_importance_sampling_plan.md) §13 の本番の検証です。真の確率が式で分かる 2 つのモデルで、
固定 N の比較（通常 MC と重点サンプリング）を 2,000 回くり返しました。

### 方法

- 道具: 上と同じ `tools/validation/coverage_experiment.py` の engine `importance_fixed`。実験で使う
  `run_strict_fixed_importance_sampling_comparison` をそのまま呼び、1 回の実行で通常 MC と重点サンプリング（IS）の推定値と区間を得ます。
- モデル A: スカラー OU（dX = −X dt + dW、X₀ = 0、時間 1、dt = 0.01）。事象は終端の X が 3σ・4σ を超えること（片側・両側）。
- モデル B: 拡大 OU（2 次元、ノイズは 1 チャネル）。事象は終端の x が 3σ を超えること（片側）。
- 真値: Euler–Maruyama で離散化したモデルの終端分布（正規分布）から求めた厳密な確率。
- 提案分布 Q: `configs/is_final/` に固定した最終プラン（pilot で選んだもの。選んだ記録は `configs/is_tuning/*/records/`）。
  pilot は root entropy 20261023、この検証は seed 20261101〜 で、乱数の系列は別です。

| Q | 内容 |
|---|---|
| Q0 | Q = P（重み 1。通常 MC と同じ分布で、IS の集計の確認用） |
| Q1 | 時刻区分ごとの Gaussian 平均（上側へ一方向に押す） |
| Q1d | Q1 に防御的混合 β = 0.2（重みの上限 1/β = 5） |
| Q2 | Q1 と同じ平均で、分散も変える |
| Q3 | 状態に依存する平均（時刻区分ごとのアフィン） |
| Q4 | Q3 と同じ規則の Student-t（ν = 5） |
| Q5 | 経路単位の 2 成分混合（片側: 強さの違う 2 つの Q1。両側: 上向きと下向き） |

- N: 通常 MC 1,000 経路 + IS 1,000 経路。名目の信頼度は 95%。
- 区間: 通常 MC は Wilson、IS は正規近似（診断用）、Hoeffding と経験的 Bernstein（保証の確認用。重みに上限があるときだけ作れる）。
- 事象を 1 件も観測しなかった回は、正規近似の区間を作らず（情報不足）、被覆していない回として数えます。
- 効率比は (通常 MC の RMSE ÷ IS の RMSE)²、つまり同じ精度に通常 MC が何倍の経路を要するかです。1 経路の時間は、Q0 が約 1.8 ms、
  Q1〜Q5 が 2.0〜3.4 ms（30 並列）なので、時間あたりでは効率比を 0.5〜0.9 倍して読みます。
- 実施: 2026-10-23（コミット `794a628` 以降のコード）。35 条件 × 2,000 回。結果は
  [data/is_coverage_n1000_summary.json](data/is_coverage_n1000_summary.json)。

### 結果（N = 1,000）

表の [ ] は被覆率の 95% Clopper-Pearson 区間です。上端が 95% に届かないものを太字にしました。
「—」は、重みに上限が無いため保証用の区間を作れない Q です。

| 条件 | Q | 正規近似 [CP 区間] | 事象なし | Hoeffding（平均幅） | 経験的 Bernstein（平均幅） | 相対 RMSE | 効率比 | 推定値の平均 / 中央値（真値比） |
|---|---|---|---|---|---|---|---|---|
| A・3σ・片側（P = 0.00135） | 通常 MC（Wilson） | 95.0% [94.0, 95.9] | 26.8% | — | — | 0.856 | 1 | 0.98 / — |
| | Q0 | **76.7% [74.8, 78.5]** | 23.2% | 100.0%（0.044） | 100.0%（0.017） | 0.849 | 1.02 | 1.03 / 0.74 |
| | Q1 | 95.5% [94.4, 96.3] | 0.0% | — | — | 0.061 | 196 | 1.00 / 1.00 |
| | Q1d | 94.8% [93.7, 95.7] | 0.0% | 100.0%（0.22） | 100.0%（0.063） | 0.070 | 148 | 1.00 / 1.00 |
| | Q2 | **92.7% [91.4, 93.8]** | 0.0% | — | — | 0.138 | 38.6 | 1.01 / 1.00 |
| | Q3 | **69.0% [66.9, 71.0]** | 0.0% | — | — | 1.239 | 0.477 | 1.00 / 0.88 |
| | Q4 | **42.6% [40.4, 44.8]** | 0.0% | — | — | 4.512 | 0.036 | 0.91 / 0.56 |
| | Q5 | 94.9% [93.8, 95.8] | 0.0% | — | — | 0.067 | 163 | 1.00 / 1.00 |
| A・3σ・両側（P = 0.0027） | 通常 MC（Wilson） | 94.7% [93.6, 95.6] | 6.7% | — | — | 0.599 | 1 | 0.99 / — |
| | Q0 | 94.3% [93.2, 95.3] | 5.6% | 100.0%（0.046） | 100.0%（0.019） | 0.603 | 0.988 | 1.02 / 1.11 |
| | Q1 | **0.0% [0.0, 0.2]** | 0.0% | — | — | 0.500 | 1.44 | 0.50 / 0.50 |
| | Q1d | **23.8% [22.0, 25.8]** | 0.0% | 100.0%（0.22） | 100.0%（0.068） | 0.980 | 0.374 | 1.01 / 0.51 |
| | Q2 | **0.4% [0.2, 0.8]** | 0.0% | — | — | 0.501 | 1.43 | 0.50 / 0.50 |
| | Q3 | **92.3% [91.1, 93.5]** | 0.0% | — | — | 0.099 | 36.6 | 1.00 / 0.99 |
| | Q4 | **70.0% [68.0, 72.1]** | 0.0% | — | — | 0.978 | 0.376 | 0.98 / 0.81 |
| | Q5 | **94.0% [92.8, 95.0]** | 0.0% | — | — | 0.061 | 95.5 | 1.00 / 1.00 |
| A・4σ・片側（P = 3.17e-05） | 通常 MC（Wilson） | 96.4% [95.5, 97.2] | 96.4% | — | — | 6.127 | 1 | 1.17 / — |
| | Q0 | **2.9% [2.2, 3.7]** | 97.2% | 100.0%（0.043） | 100.0%（0.012） | 5.392 | 1.29 | 0.92 / 0.00 |
| | Q1 | 94.6% [93.5, 95.5] | 0.0% | — | — | 0.072 | 7.23e+03 | 1.00 / 1.00 |
| | Q1d | 94.8% [93.8, 95.8] | 0.0% | 100.0%（0.21） | 100.0%（0.061） | 0.082 | 5.57e+03 | 1.00 / 1.00 |
| | Q2 | **92.0% [90.7, 93.1]** | 0.0% | — | — | 0.158 | 1.5e+03 | 1.01 / 1.00 |
| | Q3 | **63.7% [61.6, 65.9]** | 0.0% | — | — | 1.831 | 11.2 | 1.01 / 0.83 |
| | Q4 | **36.4% [34.3, 38.6]** | 0.0% | — | — | 3.087 | 3.94 | 0.80 / 0.47 |
| | Q5 | 94.9% [93.8, 95.8] | 0.0% | — | — | 0.086 | 5.09e+03 | 1.00 / 1.00 |
| A・4σ・両側（P = 6.33e-05） | 通常 MC（Wilson） | **93.5% [92.3, 94.5]** | 93.5% | — | — | 4.244 | 1 | 1.09 / — |
| | Q0 | **6.1% [5.1, 7.2]** | 93.9% | 100.0%（0.043） | 100.0%（0.013） | 3.872 | 1.2 | 0.98 / 0.00 |
| | Q1 | **0.0% [0.0, 0.2]** | 0.0% | — | — | 0.500 | 72 | 0.50 / 0.50 |
| | Q1d | **0.7% [0.3, 1.1]** | 0.0% | 100.0%（0.21） | 100.0%（0.062） | 6.343 | 0.448 | 1.01 / 0.50 |
| | Q2 | **1.0% [0.6, 1.5]** | 0.0% | — | — | 0.502 | 71.3 | 0.50 / 0.50 |
| | Q3 | **91.3% [90.0, 92.5]** | 0.0% | — | — | 0.121 | 1.22e+03 | 1.00 / 0.98 |
| | Q4 | **67.5% [65.3, 69.5]** | 0.0% | — | — | 1.515 | 7.85 | 1.02 / 0.77 |
| | Q5 | 94.0% [92.9, 95.0] | 0.0% | — | — | 0.072 | 3.5e+03 | 1.00 / 1.00 |
| B・3σ・片側（P = 0.00135） | 通常 MC（Wilson） | 95.5% [94.4, 96.3] | 26.2% | — | — | 0.860 | 1 | 1.00 / — |
| | Q0 | **74.1% [72.1, 76.0]** | 25.9% | 100.0%（0.044） | 100.0%（0.016） | 0.859 | 1 | 1.00 / 0.74 |
| | Q1 | 94.2% [93.0, 95.1] | 0.0% | — | — | 0.066 | 172 | 1.00 / 1.00 |
| | Q1d | 94.0% [92.9, 95.0] | 0.0% | 100.0%（0.22） | 100.0%（0.063） | 0.076 | 130 | 1.00 / 1.00 |
| | Q2 | **92.8% [91.6, 93.9]** | 0.0% | — | — | 0.139 | 38.5 | 1.01 / 1.00 |
| | Q3 | **25.4% [23.5, 27.3]** | 0.0% | — | — | 1.392 | 0.382 | 0.69 / 0.48 |
| | Q4 | **16.2% [14.6, 17.8]** | 0.0% | — | — | 1.277 | 0.454 | 0.43 / 0.25 |
| | Q5 | **93.8% [92.7, 94.8]** | 0.0% | — | — | 0.074 | 137 | 1.00 / 1.00 |

### 分かったこと

1. **保証用の区間（Hoeffding、経験的 Bernstein）は、作れたすべての条件で約束を守りました。** Q0 と Q1d の 10 条件すべてで 100%
   [99.8, 100] です。代わりに幅は対象確率の約 10〜7,000 倍あり、計画どおり、効率の比較には使えません。
   経験的 Bernstein の幅は、Hoeffding の約 1/3 です。
2. **Q が事象の起こり方に合っていれば、正規近似の区間はほぼ 95% で、効率は大きく上がります。** 片側の事象では Q1・Q1d・Q5 が
   93.8〜95.5% で、通常 MC と比べた効率比は 3σ で 130〜196 倍、4σ で 5,000〜7,200 倍です。両側の事象では Q5（上下の混合）が
   94.0% で、効率比は 3σ で 96 倍、4σ で 3,500 倍です。Q2 は効率が下がり、被覆率も 92〜93% でした。
3. **片方向の Q を両側の事象に使うと、推定値は真値のほぼ半分になり、被覆率は 0〜1% です。** Q1・Q2 の Gaussian の drift は
   支持域が全体なので、通常 IS の推定量は不偏です（期待値は真値）。ただし Q が下側の事象を引く確率は極端に小さく、引いた回には
   極端に大きい重みが付きます。2,000 回の反復でも下側の寄与は観測されず（2,000 回の平均も真値の 0.50 倍）、有限の反復では
   上側の半分だけが見えます。**推定量の偏りではなく、下側の寄与が実際上観測されない（分散が極端に大きい）ためです**（2026-11-17 に
   解釈を修正。以前は「偏り」と書いていました）。推定値の分散は小さく見えるので、pilot の相対標準誤差では見分けられません
   （pilot でも推定値は半分でした）。防御的混合（Q1d）では重みに上限 1/β があり、2,000 回の平均は真値の 1.01 倍と正しくなりますが、
   下側の事象を引いた回だけ値が跳ぶので（中央値は真値の 0.51 倍）、正規近似の区間は 24%（3σ）・0.7%（4σ）しか被覆しません。
   このとき正しいのは保証用の区間だけです。
4. **Student-t（Q4）と、片側の事象での状態依存の平均（Q3）は、重みの裾が重く、N = 1,000 では使えません。** 多くの回で推定値は
   真値より小さく（中央値は真値の 0.25〜0.88 倍）、まれに真値の数十〜188 倍の値が出ます（上位 1% の回が合計の 7〜22% を占める）。
   被覆率は 16〜70%、効率比は 1 未満になる条件もあります。両側の事象での Q3 は、被覆率 91〜92%、効率比 37 倍（3σ）・
   1,200 倍（4σ）で、Q5 には及びませんが使える範囲でした。モデル B の Q3・Q4 では、2,000 回の平均でも真値の 0.69・0.43 倍に
   とどまりました。同じ規則のモデル A の片側で平均がほぼ真値（Q3 で 0.997 倍）であること、外れの形が中央値の偏りとまれな
   大きな値であることから、実装の誤りではなく、重みの分散が非常に大きい（無限の可能性がある）提案分布だと判断しています。
   ただし、これは経験的な判断で、重みの分散の有限性は確かめていません。pilot（1,000 経路 × 数試行）ではこれを見分けられず、
   Q3・Q4 を候補の 1 位に選んでいました。
5. **Q0（Q = P）は、通常 MC と同じ精度でした。** 効率比は 0.99〜1.3 倍で、IS の集計（対数領域、ゼロ重み）が通常 MC と
   一致することを確かめられます。稀な事象では事象なしの回が多く（3σ 片側 23%、4σ 93〜97%）、正規近似の区間はその分だけ欠けます。
   区間が欠けた回は「外れ」ではなく「事象が観測されず区間を作れなかった」回なので、全体の被覆率と、区間がある回だけの被覆率を
   分けて示します。区間がある回だけでは 99.9〜100% で、全体の被覆率（2.9〜94.3%）との差は区間の欠落によるものです。
6. **通常 MC の Wilson 区間は、4σ 両側で 93.5% [92.3, 94.5] と約束を下回りました。** 事象がほぼ観測されない（93.5% の回で 0 件）
   ためで、上の bernoulli の結果とは別の、極端に稀な事象での性質です。

### 結果（N = 10,000）

同じ 35 条件を、N = 10,000（通常 MC 10,000 経路 + IS 10,000 経路）で 2,000 回ずつくり返しました。seed は 20270101〜で、
N = 1,000 の seed とは重なりません。2026-10-23〜25 に実行しました（コード `34370ff`、途中で 1 回再起動し、中断した 1 条件だけを
やり直しました）。結果は [data/is_coverage_n10000_summary.json](data/is_coverage_n10000_summary.json)。

相対 RMSE の「縮み」は N = 1,000 の値 ÷ N = 10,000 の値です。重みの分散が有限なら、約 √10 ≈ 3.16 倍に縮みます。
効率比と推定値の平均・中央値は N = 10,000 の値です。

| 条件 | Q | 正規近似 N=1,000 | 正規近似 N=10,000 [CP 区間] | 相対 RMSE 1,000 → 10,000（縮み） | 効率比 | 推定値の平均 / 中央値（真値比） |
|---|---|---|---|---|---|---|
| A・3σ・片側（P = 0.00135） | 通常 MC（Wilson） | 95.0% | 94.8% [93.7, 95.7] | 0.856 → 0.272（×3.15） | 1 | 1.00 / — |
| | Q0 | 76.7% | 94.8% [93.7, 95.7] | 0.849 → 0.272（×3.12） | 1 | 1.00 / 0.96 |
| | Q1 | 95.5% | **93.6% [92.4, 94.6]** | 0.061 → 0.020（×3.08） | 187 | 1.00 / 1.00 |
| | Q1d | 94.8% | 94.5% [93.4, 95.5] | 0.070 → 0.023（×3.09） | 143 | 1.00 / 1.00 |
| | Q2 | 92.7% | 94.3% [93.2, 95.3] | 0.138 → 0.043（×3.17） | 39.2 | 1.00 / 1.00 |
| | Q3 | 69.0% | **65.6% [63.5, 67.7]** | 1.239 → 0.228（×5.43） | 1.42 | 0.96 / 0.93 |
| | Q4 | 42.6% | **47.4% [45.2, 49.7]** | 4.512 → 0.875（×5.15） | 0.0965 | 0.87 / 0.71 |
| | Q5 | 94.9% | 95.4% [94.4, 96.3] | 0.067 → 0.021（×3.16） | 164 | 1.00 / 1.00 |
| A・3σ・両側（P = 0.0027） | 通常 MC（Wilson） | 94.7% | 95.0% [93.9, 95.9] | 0.599 → 0.196（×3.06） | 1 | 1.00 / — |
| | Q0 | 94.3% | 94.9% [93.8, 95.8] | 0.603 → 0.195（×3.09） | 1.01 | 1.00 / 1.00 |
| | Q1 | 0.0% | **0.0% [0.0, 0.2]** | 0.500 → 0.500（×1.00） | 0.153 | 0.50 / 0.50 |
| | Q1d | 23.8% | **93.7% [92.5, 94.7]** | 0.980 → 0.306（×3.20） | 0.41 | 1.00 / 1.04 |
| | Q2 | 0.4% | **0.0% [0.0, 0.2]** | 0.501 → 0.501（×1.00） | 0.153 | 0.50 / 0.50 |
| | Q3 | 92.3% | 94.0% [92.9, 95.0] | 0.099 → 0.034（×2.94） | 33.8 | 1.00 / 1.00 |
| | Q4 | 70.0% | **82.2% [80.5, 83.9]** | 0.978 → 0.339（×2.88） | 0.333 | 1.00 / 0.94 |
| | Q5 | 94.0% | 95.0% [94.0, 96.0] | 0.061 → 0.019（×3.19） | 104 | 1.00 / 1.00 |
| A・4σ・片側（P = 3.17e-05） | 通常 MC（Wilson） | 96.4% | 95.6% [94.6, 96.5] | 6.127 → 1.785（×3.43） | 1 | 0.99 / — |
| | Q0 | 2.9% | **26.7% [24.7, 28.6]** | 5.392 → 1.731（×3.11） | 1.06 | 0.97 / 0.00 |
| | Q1 | 94.6% | **93.6% [92.4, 94.6]** | 0.072 → 0.023（×3.11） | 5.93e+03 | 1.00 / 1.00 |
| | Q1d | 94.8% | **94.0% [92.8, 95.0]** | 0.082 → 0.026（×3.11） | 4.58e+03 | 1.00 / 1.00 |
| | Q2 | 92.0% | 94.3% [93.2, 95.3] | 0.158 → 0.050（×3.18） | 1.29e+03 | 1.00 / 1.00 |
| | Q3 | 63.7% | **62.4% [60.2, 64.5]** | 1.831 → 0.308（×5.94） | 33.5 | 0.96 / 0.90 |
| | Q4 | 36.4% | **40.5% [38.3, 42.6]** | 3.087 → 1.462（×2.11） | 1.49 | 0.84 / 0.63 |
| | Q5 | 94.9% | 95.5% [94.5, 96.4] | 0.086 → 0.027（×3.18） | 4.37e+03 | 1.00 / 1.00 |
| A・4σ・両側（P = 6.33e-05） | 通常 MC（Wilson） | 93.5% | 97.3% [96.5, 98.0] | 4.244 → 1.248（×3.40） | 1 | 1.00 / — |
| | Q0 | 6.1% | **48.4% [46.2, 50.7]** | 3.872 → 1.247（×3.11） | 1 | 1.03 / 0.00 |
| | Q1 | 0.0% | **0.0% [0.0, 0.2]** | 0.500 → 0.500（×1.00） | 6.22 | 0.50 / 0.50 |
| | Q1d | 0.7% | **6.2% [5.2, 7.4]** | 6.343 → 2.047（×3.10） | 0.372 | 1.02 / 0.50 |
| | Q2 | 1.0% | **0.0% [0.0, 0.2]** | 0.502 → 0.501（×1.00） | 6.22 | 0.50 / 0.50 |
| | Q3 | 91.3% | **92.3% [91.1, 93.5]** | 0.121 → 0.042（×2.86） | 868 | 1.00 / 1.00 |
| | Q4 | 67.5% | **77.8% [75.9, 79.6]** | 1.515 → 0.428（×3.54） | 8.52 | 1.00 / 0.92 |
| | Q5 | 94.0% | 95.2% [94.2, 96.1] | 0.072 → 0.023（×3.19） | 3.08e+03 | 1.00 / 1.00 |
| B・3σ・片側（P = 0.00135） | 通常 MC（Wilson） | 95.5% | 94.2% [93.1, 95.2] | 0.860 → 0.273（×3.15） | 1 | 1.00 / — |
| | Q0 | 74.1% | 94.9% [93.8, 95.8] | 0.859 → 0.272（×3.17） | 1.01 | 1.01 / 0.96 |
| | Q1 | 94.2% | 94.7% [93.6, 95.6] | 0.066 → 0.021（×3.20） | 177 | 1.00 / 1.00 |
| | Q1d | 94.0% | 95.0% [93.9, 95.9] | 0.076 → 0.024（×3.20） | 134 | 1.00 / 1.00 |
| | Q2 | 92.8% | 95.5% [94.4, 96.3] | 0.139 → 0.045（×3.06） | 36.3 | 1.00 / 1.00 |
| | Q3 | 25.4% | **22.2% [20.4, 24.1]** | 1.392 → 0.933（×1.49） | 0.0857 | 0.69 / 0.58 |
| | Q4 | 16.2% | **16.4% [14.8, 18.1]** | 1.277 → 1.213（×1.05） | 0.0507 | 0.52 / 0.34 |
| | Q5 | 93.8% | 94.9% [93.8, 95.8] | 0.074 → 0.023（×3.24） | 145 | 1.00 / 1.00 |

### 分かったこと（N = 10,000）

1. **保証用の区間は、N = 10,000 でも 10 条件すべてで 100% [99.8, 100] でした。** §13 の基準を満たしています。平均の幅は、
   Hoeffding が約 1/3（1/√10）に、経験的 Bernstein が 1/4.6〜1/9.8 に縮みました。経験的 Bernstein は分散に適応し、
   N が大きいと 1/N の項が効かなくなるためです。それでも幅は対象確率の約 6 倍（3σ 片側、Q1d）〜42 倍（4σ 片側、Q0）あり、
   効率の比較には使えないことは変わりません。
2. **事象に合った Q（Q1・Q1d・Q2・Q5）は、相対 RMSE が √10 のとおりに縮みました（×3.06〜3.24）。** 重みの分散が有限な場合の
   ふるまいです。効率比も N = 1,000 とほぼ同じです（3σ で 36〜187 倍、4σ で 1,300〜5,900 倍）。
   正規近似の区間は、Q5 が全条件で 94.9〜95.5%、Q2（片側）が 92〜93% から 94.3〜95.5% に上がりました。
   ただし **Q1 の片側は 93.6〜94.7%** で、モデル A の 3σ・4σ の片側は Clopper-Pearson 区間の上端が 94.6% と、名目をわずかに
   下回りました（N = 1,000 では 94.2〜95.5%）。Q1d の 4σ 片側も、上端がわずかに 95% に届きません（94.0% [92.8, 95.0]）。正規近似の区間には保証がなく、N を増やせば必ず 95% に近づくわけではありません。
3. **片方向の Q を両側の事象に使った場合（Q1・Q2）は、N を増やしても推定値は真値の 0.50 倍のままで、被覆率は 0% です。**
   相対 RMSE は 0.50 から縮みません（×1.00）。推定量は不偏ですが、下側の寄与が実際上観測されない状態は N を 10 倍にしても
   変わらず、現実的な標本数では直りません（2026-11-17 に解釈を修正）。防御的混合（Q1d）は、3σ 両側では
   被覆率が 23.8% → 93.7% に上がりましたが、4σ 両側では 0.7% → 6.2% にとどまります（中央値は真値の 0.50 倍のまま）。
   下側の事象を引く確率が β × P（下側）≈ 6×10⁻⁶ なので、N = 10,000 でもほとんど引けないためです。
4. **Q3・Q4 は、片側の事象では N を 10 倍にしても被覆率が上がりません（Q3 62〜66%、Q4 40〜47%、モデル B は 16〜22%）。**
   モデル B の Q3・Q4 は、2,000 回の平均でも真値の 0.69・0.52 倍で、相対 RMSE もほとんど縮みません（×1.49・×1.05）。
   これは、重みの分散が無限か非常に大きいときのふるまいで、N = 1,000 での判断と合います。モデル A の片側の Q3 は、相対 RMSE が
   √10 より速く縮みましたが（×5.4〜5.9）、これは N = 1,000 の RMSE が少数の巨大な値で決まっていたためで、推定値の中央値は
   真値の 0.90〜0.93 倍のまま、被覆率も上がっていません。両側の Q3 は 92.3〜94.0% で、使える範囲のままです。
5. **Q0（Q = P）は、N = 10,000 でも通常 MC と同じ精度でした**（効率比 1.00〜1.06、相対 RMSE ×3.09〜3.17）。3σ では事象なしの回が
   なくなり、被覆率は 94.8〜94.9% です。4σ ではまだ 52〜73% の回で事象が出ず、被覆率は 27〜48% です。
   区間がある回だけの被覆率は 94.8〜100% です。
6. **通常 MC の Wilson 区間は、全条件で 94.2〜97.3% でした。** N = 1,000 で下回った 4σ 両側（93.5%）も、97.3% になりました。

### 再現

```bash
OMP_NUM_THREADS=1 python3 -m tools.validation.coverage_experiment --reps 2000 --seed-base 20261101 \
  --scenarios $(python3 -m tools.validation.coverage_experiment --list | grep -o '^is_final_[^:]*_n1000') \
  --output-dir artifacts/coverage_final_n1000
```

N = 10,000 は条件ごとに実行し、中断しても失うのは 1 条件（28 並列で約 1 時間）だけにしました。

```bash
for name in $(python3 -m tools.validation.coverage_experiment --list | grep -o '^is_final_[^:]*_n10000'); do
  [ -f "artifacts/coverage_final_n10000/$name/summary.json" ] && continue
  OMP_NUM_THREADS=1 python3 -m tools.validation.coverage_experiment --reps 2000 --workers 28 --seed-base 20270101 \
    --scenarios "$name" --output-dir "artifacts/coverage_final_n10000/$name"
done
```

### 制約

- 1 経路の時間は N = 10,000 で 1.7〜3.3 ms（28 並列）。35 条件の合計は約 34 時間でした。
- 真値があるのは A・B だけです。モデル C・D（U ターン）は参照の MC と比べます（`tools/validation/compare_to_reference.py`）。
- Q の候補は pilot で選んだ 1 つずつです。Q3・Q4 の結果は、この調整のしかたでの結果で、状態依存の平均や Student-t 一般の性質ではありません。

## 正解が分かる対象での追加検証（2026-11-17）

これまで確かめていなかった手法（FT4D、自己正規化 IS、重み付き逐次判定、GP 探索）と、DKW の別の分位点・分布関数の帯全体を、
正解が分かる 2 つの対象で確かめました。条件は実行前に固定しました。

- 有限二状態 [targets/two_state/](../../targets/two_state/)：Y は P のもとで Bernoulli(p)、Q のもとで Bernoulli(q)。重みは p/q と (1−p)/(1−q) の 2 値です。
- 既知の領域 [targets/known_region/](../../targets/known_region/)：[−1, 1]² の半平面 x1 + x2 ≥ 0 と、中心 (0.2, −0.2)・半径 0.2 の円です。

### 方法

- 道具：`tools/validation/ch6_pending/`（入口は `run.py`）。どの項目も本番の共通コードを通します。具体的には、`ImportanceSamplingRunner`、
  評価の自己正規化 IS・重み付き逐次、本番の 3 段階の GP 探索、`FT4DCalculator`、DKW の停止規則のクラスです。DKW の停止規則は、
  分位点 q だけを変えて組み立てます。
- 正解との比較は、被検査のコードを使わずに別に書いた計算で行います。使った計算は、有限和、(n, K_n) の再帰による停止確率、
  正確な二項分布の裾、Kolmogorov 分布（`scipy.stats.kstwo`）、集合の列挙、解析的な領域です。
- くり返し：GP は各条件 100 回、それ以外は各条件 2,000 回。合計 40,400 回、30 並列で約 7 時間でした（コミット `a9e9e10`、
  `artifacts/ch6_pending_20261117/`）。種の範囲は項目ごとに分けました。表の [ ] は割合そのものの 95% Clopper-Pearson 区間です。

### 結果

| 項目 | 条件 | 結果 | 正解（独立計算） |
|---|---|---|---|
| FT4D の集合計算 | 重複・互いに素・包含・複合木 | 集合ありの率はすべて一致、率だけの min は常に上界 | 集合の列挙 |
| FT4D の認識率判定 | r0 = 0.9、ε = 0.025、3 事象、δ = 0.05 | n = 3830、閾値 3543 | 同じ値 |
| 〃 | 真の r = 0.925 | 合格率 49.25% [47.04, 51.47] | 50.96% |
| 〃 | 真の r = 0.899 / 0.95 | 0/2000 / 2000/2000 | 1.4×10⁻⁸ / ≈ 1 |
| 自己正規化 IS | p = 0.01、q = 0.1、N = 1,000 | 被覆率 94.40% [93.30, 95.37] | 94.44% |
| 重み付き逐次判定 | q = 0.5、W = 2、仮説 ≤ 0.1 / ≥ 0.3、δ = 0.05、上限 20,000 | p = 0.05：全回で正しく帰無（中央値 18,699 件）。p = 0.1・0.2・0.3：全回で未決着。p = 0.5：全回で正しく対立（中央値 852 件）。どの判断時点でも区間は真値を外さず | 同じ（停止数の中央値も一致） |
| 正規近似の幅で止める IS | p = 0.01、q = 0.1、全幅 0.01 | 停止時の被覆率 74.40% [72.43, 76.30]（分散 0 の修正後。修正前 73.75%） | 保証なし（区間の計算は全回一致） |
| DKW の帯全体 | n = 4612（k = 1） | 帯が分布関数を含む 94.40% [93.30, 95.37] | 95.07% |
| 〃 | n = 4700（k = 1） | 95.25% [94.22, 96.14] | 95.07% |
| 〃 | n = 5985（k = 3、δ/3） | 98.45% [97.81, 98.94] | 98.36% |
| DKW の別の分位点 | Exp(1)、固定 n = 1,000、u = 0.5 / 0.95 | 99.35% / 100% | ≥ 95% |
| 〃 | 固定 n = 500、u = 0.95 | 100%（上端は全回 +∞） | ≥ 95% |
| 〃 | 逐次（幅 0.3）、u = 0.5 | 100%（中央値 1,690 件 / 段階ごとの方式 800 件） | ≥ 95% |

GP 探索は、同じ点数で一様に選んだ場合と、同じ学習の規則で比べました（予測領域は GP の平均 > 0.5、201 × 201 格子）。

| 領域 | 予算 | IoU の平均（GP / 一様） | 境界距離の平均（GP / 一様） | 発見率（GP / 一様） |
|---|---|---|---|---|
| 半平面 | 100 | 0.881 / 0.925 | 0.109 / 0.063 | 100% / 100% |
| 半平面 | 200 | 0.906 / 0.953 | 0.106 / 0.034 | 100% / 100% |
| 円 | 100 | 0.770 / 0.499 | 0.023 / 0.050 | 95% / 98% |
| 円 | 200 | 0.873 / 0.664 | 0.012 / 0.032 | 100% / 100% |

### 分かったこと

1. **自己正規化 IS の丸めの不具合を直しました。** 有限和との照合で、全標本が事象（k = N）のときだけ一致しませんでした。
   正規化した重みを 1 つずつ丸めてから足していたため、推定値が 1.0000000000000007 と 1 を超え、区間が失われていました。
   推定値を「重み × 値の和 ÷ 重みの和」の 1 回の割り算に直しました（コミット `a9e9e10`）。この形では推定値が常に [0, 1] に入ります。
   無作為な重みの試験では、直す前の形は 3,733 回 [0, 1] の外に出て、直した後は 0 回でした
   （`artifacts/ch6_snis_fix_20261117/`）。2026-10-09 の PRISM の自己正規化 IS 284 件は、この場合に当たっていませんでした。
2. 自己正規化 IS の反復では、bias が 7.6×10⁻⁵ で、正確値 9.9×10⁻⁶ から標準誤差の 2.8 倍離れていました。原因は、この 2,000 回の
   事象数の平均が 100.60（期待 100）だったことです。推定値は事象数の関数として正確に一致し、事象数も種から正確に再現できました。
   別の種で引いた 20,000 回では平均が 99.93 でした。以上から偶然と判断しました。
3. 重み付き逐次判定は保証どおりで、結果と停止数の分布も正確計算と一致しました。ただし、重みの上限 W = 2 の Hoeffding 半径は保守的です。
   上限 20,000 件の中では、仮説の境界（0.1・0.3）や間の値（0.2）は決着しません。
4. **正規近似の幅で止める方式は、保証のある方式の代わりになりません。** 推定値が真値より小さい回は分散も小さく見積もられ、
   早く止まります。そのため、推定値が真値未満で止まった回の被覆率は 58%、それ以外は 96% でした。
   標本の分散で幅を決めて逐次に止める方式は漸近的にしか被覆率を保証せず（Chow and Robbins 1965、Glynn and Whitt 1992）、
   有限標本では被覆率が名目を下回ることが知られています（Singham and Schruben 2012、Singham 2014）。今回の結果はこれと一致します。
   改善策（最初の標本数を増やす、幅に正の項を足す）は方式の変更になるため、入れていません。
5. **（修正済み）全ての寄与が等しいとき、幅 0 の区間を出していました。** 修正前の実行では、2,000 回中 13 回で最初の 2 標本がどちらも事象でした。
   寄与が等しいので標本の分散が 0 になり、幅 0 の区間で n = 2 で止まっていました。自己正規化 IS も、全標本が事象のときに区間 (1, 1) を
   出していました。分散 0 は、事象がない場合と同じく誤差について情報がない状態です。そこで、通常 IS と自己正規化 IS の両方で、
   この場合は点推定だけを出して区間を出さないように直しました（コミット `34bc789`）。幅で止める規則は標本を集め続けます。
   同じ種で実行し直すと、変わったのはこの 13 回だけで（108〜180 標本で止まり、すべて被覆）、被覆率は 73.75% から 74.40% に、
   RMSE は 0.0082 から 0.0038 になりました（`artifacts/ch6_is4w_zero_variance_fix_20261117/`）。自己正規化 IS の有限和との照合も、
   新しい規則で全ての k が一致しました。重みが連続な対象（AWSIM・SDE）で寄与が全て等しくなるのは事象がない場合だけなので、
   既存の結果には影響しません。
6. DKW は分布関数の帯全体でも、5% 点以外の分位点でも保証どおりでした。帯の被覆率は Kolmogorov 分布の正確値と一致します
   （DKW の定数は n が大きいとほぼ正確なので、95% に近い値になります）。
7. GP 探索の良し悪しは領域によります。小さな円では境界をよく捉えましたが、大きな半平面では一様に選んだ場合より悪く、
   回によるばらつきも大きくなりました（予算 100 で IoU の 5% 点は 0.48）。

### 再現

```bash
OMP_NUM_THREADS=1 python3 -m tools.validation.ch6_pending.run --workers 30 \
  --output-dir artifacts/ch6_pending
```

`--pilot 3` のように回数を与えると、各条件をその回数だけ動かして所要時間を見積もれます。`--items` で項目を選べます。途中で止めても、同じコマンドで `runs.jsonl` から続きを実行します。
結果は `summary.json`（反復の集計）、`independent_checks.json`（独立計算）、`p1_tables.json`（既存の個票の再集計）、`runs_<項目>.csv` に保存されます。

### 制約

- 対象は正解を式で書ける単純なものです。手法の計算と保証の確認であり、実際の対象での性能を示すものではありません。
- 誤りの確率が非常に小さい条件（FT4D の誤合格、重み付き逐次の非被覆）では、0/2,000 は「稀な誤りがない」ことの精密な確認ではありません。
  その確率は正確計算で確かめています。
- GP は各条件 100 回で、2 つの形と 2 つの予算だけです。

### 参考文献

- Y. S. Chow, H. Robbins. On the Asymptotic Theory of Fixed-Width Sequential Confidence Intervals for the Mean.
  *The Annals of Mathematical Statistics* 36(2):457–462, 1965. doi:10.1214/aoms/1177700156
- P. W. Glynn, W. Whitt. The Asymptotic Validity of Sequential Stopping Rules for Stochastic Simulations.
  *The Annals of Applied Probability* 2(1):180–198, 1992. doi:10.1214/aoap/1177005777
- D. I. Singham, L. W. Schruben. Finite-Sample Performance of Absolute Precision Stopping Rules.
  *INFORMS Journal on Computing* 24(4):624–635, 2012. doi:10.1287/ijoc.1110.0471
- D. I. Singham. Selecting Stopping Rules for Confidence Interval Procedures.
  *ACM Transactions on Modeling and Computer Simulation* 24(3):18, 2014. doi:10.1145/2627734
- J. Wu, R. Kawai. Stopping Rules for Monte Carlo Methods: A Review. arXiv:2510.22688 [stat.ME], 2025（第 3 版 2026）.

---

<a id="english"></a>

# English: Coverage validation of the statistical evaluation

## Purpose

A 95% confidence interval promises that, if the whole experiment is repeated, the interval contains the true value in at least 95% of
the repetitions. AWSIM cannot check this because the true collision probability is unknown. So on `bernoulli`
([targets/bernoulli/](../../targets/bernoulli/)), a target whose true probability, quantile, and mean are known exactly, the whole
experiment (collect samples → decide whether to stop → final interval) was repeated 2,000 times, and the fraction of correct results
(the coverage) was measured. The statistical evaluation and the stopping logic are shared by all targets, so the results also apply to
AWSIM, PRISM, and dynamics.

## Method

- Tool: `tools/validation/coverage_experiment.py`. It runs the production stopping logic and replaces only the dataset storage with an
  in-memory table.
  - Engine `iid`: IID-sampling targets (dynamics, bernoulli) and the `--stopping-rule` strategies
  - Engine `dkw_runner`: `DKWModeRunner`, used by `--mode dkw` / `dkw_fixed` on AWSIM and PRISM
  - Both engines use the same code for the DKW evaluation schedule (stages), interval, and estimate (`StagewiseSchedule`,
    `dkw_quantile_interval`, and `empirical_quantile` in `evaluation/stopping_rules.py`). A test checks that both make the same decisions
    on the same data.
- Evaluation timing: after every sample. This is identical to running the CLI with `--queue-high-water 1` (checked with the same
  seeds). By default the CLI issues `4 × workers` cases at a time, so it evaluates less often and collects a few extra samples after
  deciding to stop.
- Truth: the failure probability p, the 5% quantile of Exponential(λ=1), −ln(0.95) ≈ 0.0513, and the mean of Beta(2,5), 2/7.
- Correctness: the interval contains the truth (binomial, DKW), the wrong hypothesis was not accepted (SPRT), or the relative error is
  within ε (EBStop).
- Repetitions: 2,000 per condition. The brackets [ ] are 95% Clopper-Pearson intervals of the coverage itself.
- Run on 2026-10-18 (code from commit `d9028e8` on). The DKW rows were measured again on 2026-10-19 after fixing the legacy interval
  ends (Finding 4) and the evaluation schedule of sequential `dkw` (Finding 3); the earlier values are kept in ( ).
- Originals: the per-repetition files of 2026-10-18 are in `artifacts/coverage_20261018_iid_v2/` (legacy statistical modes) and
  `artifacts/coverage_20261018_rules/` (`--stopping-rule`). The files of the DKW rows measured again on 2026-10-19 were not kept, so
  those conditions were run again on 2026-11-17 with the same settings and seeds (commit `b7d3282`,
  `artifacts/coverage_20261117_dkw_remeasure/`); every coverage and mean sample count in the tables was reproduced.
- Published per-repetition files: copies of the runs cited here that were taken with the fixed code are in
  [results/validation/](../../results/validation/) (see the README there). Runs taken with code before a fix are not published:
  the values in ( ), that is the DKW rows of 2026-10-18, and the IS-4-WIDTH runs before the zero-width interval fix.

## Results

### Legacy statistical modes (the current default)

| Condition | Correct | Mean sample size |
|---|---|---|
| Binomial, Wilson, one evaluation at n=100 (p=0.05) | 97.4% [96.6, 98.1] | 100 |
| Binomial, Clopper-Pearson, one evaluation at n=100 (p=0.05) | 98.7% [98.1, 99.1] | 100 |
| Binomial, Wilson, evaluated after every sample, stop at width 0.05 (p=0.05) | 94.95% [93.9, 95.9] | 283 |
| Binomial, Clopper-Pearson, same | 95.5% [94.5, 96.4] | 311 |
| Binomial, Clopper-Pearson + `--binomial-anytime-valid` | 100% [99.8, 100] | 1,826 |
| Binomial, Wilson / Clopper-Pearson, stop at width 0.1 (p=0.2) | 95.3% / 96.1% | 242 / 262 |
| SPRT (H0: p=0.1, H1: p=0.05, α=β=0.05), true p=0.1 / 0.05 | 94.95% / 96.65% | 145 / 163 |
| EBStop (mean of Beta(2,5), relative error 0.1) | 100% [99.8, 100] | 3,417 |
| DKW, `DKWModeRunner` `dkw_fixed` (n=500, one evaluation) | 100% [99.8, 100] (before the fix 100%) | 500 |
| DKW, `DKWModeRunner` `dkw` (sequential, width 0.15) | 100% [99.8, 100] (before the fixes **85.9%**, ends fix only 100%) | 511 (before 272, ends fix only 352) |
| DKW, IID path `dkw` (sequential, width 0.15) | 100% [99.8, 100] (before the fixes **82.6%**, ends fix only 99.9%) | 508 (before 158, ends fix only 215) |
| DKW, IID path `dkw_fixed` (n=500, one evaluation) | 100% [99.8, 100] (before: sequential, the same as `dkw`) | 500 |

### Reusing exploration data (without `--dkw-pure-smc`)

300 exploration rows biased toward short times to failure (`u_time = v²`) were present before sampling.

| Condition | Correct | New samples collected |
|---|---|---|
| `dkw` (sequential), exploration data reused with KDE weights | **11.7%** [10.3, 13.2] (before 12.6%) | 50 (before 0) |
| `dkw_fixed`, exploration data mixed in unweighted (500 new samples) | **5.0%** [4.1, 6.0] | 500 |
| `dkw` (sequential), `--dkw-pure-smc` ignores the exploration data | 100% [99.8, 100] (before the fixes 85.9%) | 511 (before 272) |

### New statistical algorithms (`--stopping-rule`)

| Rule | Correct | Mean sample size |
|---|---|---|
| `binomial_ci_fixed_strict` (n=100, p=0.05) | 98.7% [98.1, 99.1] | 100 |
| `binomial_ci_sequential_anytime` (width 0.05, p=0.05) | 100% [99.8, 100] | 2,657 |
| `binomial_ci_sequential_anytime` (width 0.1, p=0.2) | 100% [99.8, 100] | 2,158 |
| `dkw_fixed_strict` (n=1,000) | 100% [99.8, 100] | 1,000 |
| `dkw_sequential_anytime` (width 0.15) | 100% [99.8, 100] | 1,132 |
| `dkw_sequential_stagewise` (width 0.15, the same as IID-path `dkw`) | 100% [99.8, 100] | 508 |
| `sprt_wald`, true p=0.1 / 0.05 | 94.95% / 96.65% | 145 / 163 |
| `ebstop_anytime` | 100% [99.8, 100] | 3,417 |

### Several DKW metrics at once (`--dkw-simultaneous`, 2026-11-17)

`--dkw-simultaneous` of `DKWModeRunner` evaluates k metrics together, each interval at confidence 1 − δ/k (1 − δ/(2^s k) at stage s
when sequential; Bonferroni). The truths are the 5% quantiles of Exponential(1) and Beta(2,5) (independent of each other) and of t²
(completely dependent on t) from the bernoulli target; a run is correct when every interval contains its truth. DKW intervals are
conservative, so coverage alone cannot tell whether the budget was split. Each run therefore also recomputed every interval from the
samples it used, without the code under test, and recorded whether it equals the interval at δ/k (the check) and whether the
uncorrected interval differs (whether the check can tell the two apart) (commit `b7d3282`,
`artifacts/coverage_20261117_dkw_simultaneous/`).

| Condition | All intervals correct | Interval check | Differs from uncorrected | Mean samples |
|---|---|---|---|---|
| `dkw_fixed`, n = 2,000, 2 independent metrics | 100% [99.8, 100] | 2,000/2,000 equal | in every run | 2,000 |
| `dkw_fixed`, n = 2,000, 2 dependent metrics | 100% [99.8, 100] | 2,000/2,000 | in every run | 2,000 |
| `dkw_fixed`, n = 2,000, 3 metrics | 100% [99.8, 100] | 2,000/2,000 | in every run | 2,000 |
| `dkw` (sequential, width 0.15), 2 independent metrics | 100% [99.8, 100] | 2,000/2,000 | in every run | 578 |
| `dkw` (sequential, width 0.15), 2 dependent metrics | 100% [99.8, 100] | 2,000/2,000 | in every run | 576 |
| `dkw` (sequential, width 0.15), 3 metrics | 100% [99.8, 100] | 2,000/2,000 | in every run | 601 |

Sequential runs use more samples than a single metric (511) because each metric's level is stricter and the run stops only when every
metric's width reaches the target.

## Findings

1. **Intervals evaluated once, SPRT, and EBStop keep their promise.** The binomial intervals evaluated once match theory (Wilson 96.6%
   and Clopper-Pearson 98.3% at n=100, p=0.05).
2. **Stopping early lowers coverage.** Binomial intervals fall to the edge of 95% (Wilson 94.95%). Checking the interval after every
   sample and stopping as soon as it is narrow favors intervals that happen to be narrow. DKW fell to 82.6–85.9% before the fix, but
   mainly because of the bugs in Findings 4 and 3.
3. **(Fixed) Sequential `dkw` split the error rate across stages but evaluated after every sample within a stage.** Each evaluation is
   another chance to miss, so the total Σ δ/2^s < δ did not hold. Now stage s is evaluated once, when the first 50·s² samples are in,
   with error rate δ/2^s, so the guarantee holds at whatever stage the run stops. Runs stop at 50 / 200 / 450 / 800 / 1,250 samples,
   and the sample size grew about 1.45 times (352 → 511). On the IID path, `dkw_fixed` was sequential like `dkw` despite its name; it
   now evaluates once at `--max-samples`.
4. **(Fixed) Legacy DKW intervals were too narrow with few samples.** When the band width ε = √(ln(2/δ)/(2n)) exceeds the quantile q,
   the lower bound should extend to the lower support, and when the lower band never reaches q, the upper bound should be +∞
   (Howard & Ramdas 2022, eq. 14). The legacy code stopped at the smallest and largest samples, so it judged the interval sufficient
   at n=2–10, where coverage was about 10% (almost all misses had the truth below the lower bound). After fixing `evaluation/dkw.py`,
   even the sequential `dkw` covers 99.9–100%. With q=0.05 and δ=0.05, the lower bound stays at the support until n ≥ 738, so
   stopping by width effectively means "the upper bound is at most the width".
5. **Mixing in exploration data removes the guarantee almost entirely.** KDE weights barely corrected this bias, and because the
   exploration data alone already made the interval look narrow, the run stopped without collecting a single new uniform sample.
   All misses have the truth above the upper bound (the bias makes the interval too low), so the fix in Finding 4 does not change
   this. The KDE correction is an approximation.
6. **All new rules keep their promise.** In exchange, the sequential rules need 3–9 times as many samples as legacy (binomial 8–9 times, DKW about 2.2 times the fixed legacy). 100% is overly
   conservative; methods that keep the guarantee with fewer samples (such as confidence sequences) are candidates for improvement.
7. **(A bug found during validation)** The IID path seeded sample i with `seed + i`, so experiments whose seeds differed by one shared
   almost all samples (99 of 100). This is fixed by `derive_seed` in `orchestration/seeding.py`.

## Which to use

| Goal | Choice |
|---|---|
| A guarantee, with the sample size fixed in advance | `--stopping-rule binomial_ci_fixed_strict` / `dkw_fixed_strict` (choose n ≥ ln(2/δ)/(2ε²)) |
| A guarantee, stopping as soon as possible (binomial) | `--stopping-rule binomial_ci_sequential_anytime` |
| A guarantee, stopping as soon as possible (DKW) | `--mode dkw` (= `dkw_sequential_stagewise`, evaluated at stage ends only); `dkw_sequential_anytime`, which can stop at any evaluation, needs about 2.2 times as many samples |
| Speed first, an approximation is acceptable | legacy `--mode binomial_ci` / `sprt` (coverage sits at the edge, about 95%) |
| Using exploration data | No guarantee; treat the result as an empirical reference |

`--stopping-rule` currently works with IID-sampling targets and PRISM fixed parameters, not yet with the AWSIM exploration strategist.

## Reproducing

```bash
python3 -m tools.validation.coverage_experiment --list
OMP_NUM_THREADS=1 python3 -m tools.validation.coverage_experiment --reps 2000 --workers 28 \
  --output-dir artifacts/coverage
```

Per-condition results are saved in `artifacts/coverage/summary.json` and per-repetition results in `runs.csv`.
`tests/unit/tools/test_coverage_baseline.py` checks that the results of 9 conditions × 3 seeds do not change.

## Limitations

- Evaluation after every sample (the least favorable case) was measured; the effect of the evaluation interval and delays on a cluster
  was not.
- On a cluster, records arrive in the order workers finish. So that runs which end early (for example AWSIM runs that end in a collision)
  do not enter the decision first, since 2026-11-01 the IID and fixed-parameter strategies decide on the contiguous prefix of samples in
  sample order ([statistical_modes_hardening_plan.md](../statistical_modes_hardening_plan.md)). Run locally one case at a time, records
  arrive in sample order, so the results above do not change. The AWSIM GP-exploration modes do not use this yet (their guarantee is
  reported as "none").
- Only one form of exploration bias (`u_time = v²`) was used; how well KDE works depends on the bias.
- The target uses simple distributions; finite-sample coverage can depend on the shape of the distribution.

## SDE importance sampling (fixed N, models A and B)

This is the production check of §13 of the [SDE importance-sampling plan](../sde_importance_sampling_plan.md). On two models with
exactly known probabilities, the fixed-N comparison (plain MC and importance sampling) was repeated 2,000 times.

### Method

- Tool: the engine `importance_fixed` of the same `tools/validation/coverage_experiment.py`. It calls the production
  `run_strict_fixed_importance_sampling_comparison`; one run gives the estimates and intervals of plain MC and of importance sampling (IS).
- Model A: scalar OU (dX = −X dt + dW, X₀ = 0, horizon 1, dt = 0.01). The event is the terminal X beyond 3σ or 4σ (upper or two-sided).
- Model B: augmented OU (2-D, one noise channel). The event is the terminal x above 3σ.
- Truth: the exact probability under the terminal (Gaussian) law of the Euler–Maruyama-discretised model.
- Proposals Q: the final plans fixed in `configs/is_final/` (chosen by the pilot; the records are in `configs/is_tuning/*/records/`).
  The pilot used root entropy 20261023 and this check seeds from 20261101, so the random streams are separate.

| Q | Content |
|---|---|
| Q0 | Q = P (weight 1; the plain-MC law, a check of the IS aggregation) |
| Q1 | Gaussian mean per time segment (pushing one way, upward) |
| Q1d | Q1 with a defensive mixture β = 0.2 (weights bounded by 1/β = 5) |
| Q2 | Q1's mean with a changed variance |
| Q3 | State-dependent mean (affine per time segment) |
| Q4 | Student-t (ν = 5) with Q3's rule |
| Q5 | Path-level two-component mixture (upper: two Q1 of different strengths; two-sided: upward and downward) |

- N: 1,000 plain-MC paths + 1,000 IS paths. Nominal confidence 95%.
- Intervals: Wilson for plain MC; for IS the normal approximation (diagnostic) and Hoeffding and empirical Bernstein (guarantee checks,
  available only when the weights are bounded).
- A run without an observed event has no normal-approximation interval (insufficient information) and counts as not covering.
- Efficiency is (RMSE of plain MC ÷ RMSE of IS)², the factor of plain-MC paths needed for the same accuracy. A path takes about 1.8 ms
  under Q0 and 2.0–3.4 ms under Q1–Q5 (30 workers), so per unit time multiply the efficiency by 0.5–0.9.
- Run on 2026-10-23 (code from commit `794a628` on). 35 conditions × 2,000 repetitions. Results:
  [data/is_coverage_n1000_summary.json](data/is_coverage_n1000_summary.json).

### Results (N = 1,000)

Brackets [ ] are 95% Clopper-Pearson intervals of the coverage. Bold marks an upper end below 95%.
"—" marks a Q with unbounded weights, for which the guarantee intervals cannot be formed.

| Problem | Q | Normal approx. [CP interval] | No event | Hoeffding (mean width) | Empirical Bernstein (mean width) | Relative RMSE | Efficiency | Mean / median estimate (÷ truth) |
|---|---|---|---|---|---|---|---|---|
| A, 3σ, upper (P = 0.00135) | plain MC (Wilson) | 95.0% [94.0, 95.9] | 26.8% | — | — | 0.856 | 1 | 0.98 / — |
| | Q0 | **76.7% [74.8, 78.5]** | 23.2% | 100.0% (0.044) | 100.0% (0.017) | 0.849 | 1.02 | 1.03 / 0.74 |
| | Q1 | 95.5% [94.4, 96.3] | 0.0% | — | — | 0.061 | 196 | 1.00 / 1.00 |
| | Q1d | 94.8% [93.7, 95.7] | 0.0% | 100.0% (0.22) | 100.0% (0.063) | 0.070 | 148 | 1.00 / 1.00 |
| | Q2 | **92.7% [91.4, 93.8]** | 0.0% | — | — | 0.138 | 38.6 | 1.01 / 1.00 |
| | Q3 | **69.0% [66.9, 71.0]** | 0.0% | — | — | 1.239 | 0.477 | 1.00 / 0.88 |
| | Q4 | **42.6% [40.4, 44.8]** | 0.0% | — | — | 4.512 | 0.036 | 0.91 / 0.56 |
| | Q5 | 94.9% [93.8, 95.8] | 0.0% | — | — | 0.067 | 163 | 1.00 / 1.00 |
| A, 3σ, two-sided (P = 0.0027) | plain MC (Wilson) | 94.7% [93.6, 95.6] | 6.7% | — | — | 0.599 | 1 | 0.99 / — |
| | Q0 | 94.3% [93.2, 95.3] | 5.6% | 100.0% (0.046) | 100.0% (0.019) | 0.603 | 0.988 | 1.02 / 1.11 |
| | Q1 | **0.0% [0.0, 0.2]** | 0.0% | — | — | 0.500 | 1.44 | 0.50 / 0.50 |
| | Q1d | **23.8% [22.0, 25.8]** | 0.0% | 100.0% (0.22) | 100.0% (0.068) | 0.980 | 0.374 | 1.01 / 0.51 |
| | Q2 | **0.4% [0.2, 0.8]** | 0.0% | — | — | 0.501 | 1.43 | 0.50 / 0.50 |
| | Q3 | **92.3% [91.1, 93.5]** | 0.0% | — | — | 0.099 | 36.6 | 1.00 / 0.99 |
| | Q4 | **70.0% [68.0, 72.1]** | 0.0% | — | — | 0.978 | 0.376 | 0.98 / 0.81 |
| | Q5 | **94.0% [92.8, 95.0]** | 0.0% | — | — | 0.061 | 95.5 | 1.00 / 1.00 |
| A, 4σ, upper (P = 3.17e-05) | plain MC (Wilson) | 96.4% [95.5, 97.2] | 96.4% | — | — | 6.127 | 1 | 1.17 / — |
| | Q0 | **2.9% [2.2, 3.7]** | 97.2% | 100.0% (0.043) | 100.0% (0.012) | 5.392 | 1.29 | 0.92 / 0.00 |
| | Q1 | 94.6% [93.5, 95.5] | 0.0% | — | — | 0.072 | 7.23e+03 | 1.00 / 1.00 |
| | Q1d | 94.8% [93.8, 95.8] | 0.0% | 100.0% (0.21) | 100.0% (0.061) | 0.082 | 5.57e+03 | 1.00 / 1.00 |
| | Q2 | **92.0% [90.7, 93.1]** | 0.0% | — | — | 0.158 | 1.5e+03 | 1.01 / 1.00 |
| | Q3 | **63.7% [61.6, 65.9]** | 0.0% | — | — | 1.831 | 11.2 | 1.01 / 0.83 |
| | Q4 | **36.4% [34.3, 38.6]** | 0.0% | — | — | 3.087 | 3.94 | 0.80 / 0.47 |
| | Q5 | 94.9% [93.8, 95.8] | 0.0% | — | — | 0.086 | 5.09e+03 | 1.00 / 1.00 |
| A, 4σ, two-sided (P = 6.33e-05) | plain MC (Wilson) | **93.5% [92.3, 94.5]** | 93.5% | — | — | 4.244 | 1 | 1.09 / — |
| | Q0 | **6.1% [5.1, 7.2]** | 93.9% | 100.0% (0.043) | 100.0% (0.013) | 3.872 | 1.2 | 0.98 / 0.00 |
| | Q1 | **0.0% [0.0, 0.2]** | 0.0% | — | — | 0.500 | 72 | 0.50 / 0.50 |
| | Q1d | **0.7% [0.3, 1.1]** | 0.0% | 100.0% (0.21) | 100.0% (0.062) | 6.343 | 0.448 | 1.01 / 0.50 |
| | Q2 | **1.0% [0.6, 1.5]** | 0.0% | — | — | 0.502 | 71.3 | 0.50 / 0.50 |
| | Q3 | **91.3% [90.0, 92.5]** | 0.0% | — | — | 0.121 | 1.22e+03 | 1.00 / 0.98 |
| | Q4 | **67.5% [65.3, 69.5]** | 0.0% | — | — | 1.515 | 7.85 | 1.02 / 0.77 |
| | Q5 | 94.0% [92.9, 95.0] | 0.0% | — | — | 0.072 | 3.5e+03 | 1.00 / 1.00 |
| B, 3σ, upper (P = 0.00135) | plain MC (Wilson) | 95.5% [94.4, 96.3] | 26.2% | — | — | 0.860 | 1 | 1.00 / — |
| | Q0 | **74.1% [72.1, 76.0]** | 25.9% | 100.0% (0.044) | 100.0% (0.016) | 0.859 | 1 | 1.00 / 0.74 |
| | Q1 | 94.2% [93.0, 95.1] | 0.0% | — | — | 0.066 | 172 | 1.00 / 1.00 |
| | Q1d | 94.0% [92.9, 95.0] | 0.0% | 100.0% (0.22) | 100.0% (0.063) | 0.076 | 130 | 1.00 / 1.00 |
| | Q2 | **92.8% [91.6, 93.9]** | 0.0% | — | — | 0.139 | 38.5 | 1.01 / 1.00 |
| | Q3 | **25.4% [23.5, 27.3]** | 0.0% | — | — | 1.392 | 0.382 | 0.69 / 0.48 |
| | Q4 | **16.2% [14.6, 17.8]** | 0.0% | — | — | 1.277 | 0.454 | 0.43 / 0.25 |
| | Q5 | **93.8% [92.7, 94.8]** | 0.0% | — | — | 0.074 | 137 | 1.00 / 1.00 |

### Findings

1. **The guarantee intervals (Hoeffding, empirical Bernstein) kept their promise wherever they could be formed:** 100% [99.8, 100]
   in all 10 conditions (Q0 and Q1d). Their widths are about 10 to 7,000 times the target probability, so, as planned, they are not used to compare
   efficiency. Empirical Bernstein is about a third as wide as Hoeffding.
2. **When Q matches how the event happens, the normal-approximation interval is close to 95% and the efficiency gain is large.** For
   upper events Q1, Q1d and Q5 cover 93.8–95.5%, with efficiency 130–196 at 3σ and 5,000–7,200 at 4σ. For two-sided events Q5 (an
   up/down mixture) covers 94.0%, with efficiency 96 at 3σ and 3,500 at 4σ. Q2 is less efficient and covers 92–93%.
3. **A one-way Q on a two-sided event estimates about half the truth and covers 0–1%.** The Gaussian drifts of Q1 and Q2 have full
   support, so the ordinary IS estimator is unbiased (its expectation is the truth). But Q draws the lower event with an extremely small
   probability, and such a draw gets an extremely large weight. Even over 2,000 repetitions the lower contribution is never observed (the
   mean of the 2,000 estimates is also 0.50 of the truth): finite repetitions see only the upper half. **This is not a bias of the
   estimator but a lower contribution that is practically never observed (an extremely large variance)** (reinterpreted on 2026-11-17;
   earlier text called it a bias). The estimates look precise, so the pilot's relative standard error cannot detect this (the pilot
   estimate was also half). The defensive mixture (Q1d) bounds the weight by 1/β and the mean of 2,000 runs is correct (1.01 of the
   truth), but a run jumps only when it draws a lower event (median 0.51 of the truth), so the normal interval covers only 24% (3σ) and
   0.7% (4σ). Only the guarantee intervals are right here.
4. **Student-t (Q4), and the state-dependent mean (Q3) on upper events, have heavy-tailed weights and are unusable at N = 1,000.**
   Most runs underestimate (medians 0.25–0.88 of the truth) and rare runs give tens to 188 times the truth (the top 1% of runs hold
   7–22% of the total). Coverage is 16–70%, and the efficiency is below 1 in some conditions. Q3 on two-sided events covers 91–92% with
   efficiency 37 (3σ) and 1,200 (4σ): short of Q5 but usable. For model B, Q3 and Q4 average only 0.69 and 0.43 of
   the truth over 2,000 runs. Because the same rule averages close to the truth on model A's upper event (0.997 for Q3) and the failures
   take the form of a low median plus rare huge values, we read this as proposals with very large (possibly infinite) weight variance
   rather than an implementation error. This is an empirical judgement; finiteness of the weight variance was not checked. The pilot
   (1,000 paths × a few trials) could not tell and ranked Q3 and Q4 first among their candidates.
5. **Q0 (Q = P) matches plain MC:** efficiency 0.99–1.3, confirming that the IS aggregation (log space, zero weights) agrees with plain
   MC. Rare events often have no event (23% at 3σ upper, 93–97% at 4σ), and the normal interval is missing in those runs.
   A run without an interval is not a miss but a run in which no event was observed and no interval could be formed, so the coverage
   over all runs and the coverage over runs with an interval are reported separately. Over runs with an interval it is 99.9–100%;
   the gap to the coverage over all runs (2.9–94.3%) is due to missing intervals.
6. **Plain MC's Wilson interval falls short at 4σ two-sided: 93.5% [92.3, 94.5].** Events are almost never observed (0 events in 93.5%
   of runs); this is a property of extremely rare events, separate from the bernoulli results above.

### Results (N = 10,000)

The same 35 conditions were repeated 2,000 times each at N = 10,000 (10,000 plain-MC paths + 10,000 IS paths), seeding from
20270101, which does not overlap the N = 1,000 seeds. Run on 2026-10-23 to 25 (code `34370ff`; one reboot interrupted one
condition, which was rerun from the start). Results: [data/is_coverage_n10000_summary.json](data/is_coverage_n10000_summary.json).

"Shrink" is the relative RMSE at N = 1,000 divided by that at N = 10,000; with a finite weight variance it is about √10 ≈ 3.16.
Efficiency and the mean/median estimates are at N = 10,000.

| Problem | Q | Normal approx. N=1,000 | Normal approx. N=10,000 [CP interval] | Relative RMSE 1,000 → 10,000 (shrink) | Efficiency | Mean / median estimate (÷ truth) |
|---|---|---|---|---|---|---|
| A, 3σ, upper (P = 0.00135) | plain MC (Wilson) | 95.0% | 94.8% [93.7, 95.7] | 0.856 → 0.272 (×3.15) | 1 | 1.00 / — |
| | Q0 | 76.7% | 94.8% [93.7, 95.7] | 0.849 → 0.272 (×3.12) | 1 | 1.00 / 0.96 |
| | Q1 | 95.5% | **93.6% [92.4, 94.6]** | 0.061 → 0.020 (×3.08) | 187 | 1.00 / 1.00 |
| | Q1d | 94.8% | 94.5% [93.4, 95.5] | 0.070 → 0.023 (×3.09) | 143 | 1.00 / 1.00 |
| | Q2 | 92.7% | 94.3% [93.2, 95.3] | 0.138 → 0.043 (×3.17) | 39.2 | 1.00 / 1.00 |
| | Q3 | 69.0% | **65.6% [63.5, 67.7]** | 1.239 → 0.228 (×5.43) | 1.42 | 0.96 / 0.93 |
| | Q4 | 42.6% | **47.4% [45.2, 49.7]** | 4.512 → 0.875 (×5.15) | 0.0965 | 0.87 / 0.71 |
| | Q5 | 94.9% | 95.4% [94.4, 96.3] | 0.067 → 0.021 (×3.16) | 164 | 1.00 / 1.00 |
| A, 3σ, two-sided (P = 0.0027) | plain MC (Wilson) | 94.7% | 95.0% [93.9, 95.9] | 0.599 → 0.196 (×3.06) | 1 | 1.00 / — |
| | Q0 | 94.3% | 94.9% [93.8, 95.8] | 0.603 → 0.195 (×3.09) | 1.01 | 1.00 / 1.00 |
| | Q1 | 0.0% | **0.0% [0.0, 0.2]** | 0.500 → 0.500 (×1.00) | 0.153 | 0.50 / 0.50 |
| | Q1d | 23.8% | **93.7% [92.5, 94.7]** | 0.980 → 0.306 (×3.20) | 0.41 | 1.00 / 1.04 |
| | Q2 | 0.4% | **0.0% [0.0, 0.2]** | 0.501 → 0.501 (×1.00) | 0.153 | 0.50 / 0.50 |
| | Q3 | 92.3% | 94.0% [92.9, 95.0] | 0.099 → 0.034 (×2.94) | 33.8 | 1.00 / 1.00 |
| | Q4 | 70.0% | **82.2% [80.5, 83.9]** | 0.978 → 0.339 (×2.88) | 0.333 | 1.00 / 0.94 |
| | Q5 | 94.0% | 95.0% [94.0, 96.0] | 0.061 → 0.019 (×3.19) | 104 | 1.00 / 1.00 |
| A, 4σ, upper (P = 3.17e-05) | plain MC (Wilson) | 96.4% | 95.6% [94.6, 96.5] | 6.127 → 1.785 (×3.43) | 1 | 0.99 / — |
| | Q0 | 2.9% | **26.7% [24.7, 28.6]** | 5.392 → 1.731 (×3.11) | 1.06 | 0.97 / 0.00 |
| | Q1 | 94.6% | **93.6% [92.4, 94.6]** | 0.072 → 0.023 (×3.11) | 5.93e+03 | 1.00 / 1.00 |
| | Q1d | 94.8% | **94.0% [92.8, 95.0]** | 0.082 → 0.026 (×3.11) | 4.58e+03 | 1.00 / 1.00 |
| | Q2 | 92.0% | 94.3% [93.2, 95.3] | 0.158 → 0.050 (×3.18) | 1.29e+03 | 1.00 / 1.00 |
| | Q3 | 63.7% | **62.4% [60.2, 64.5]** | 1.831 → 0.308 (×5.94) | 33.5 | 0.96 / 0.90 |
| | Q4 | 36.4% | **40.5% [38.3, 42.6]** | 3.087 → 1.462 (×2.11) | 1.49 | 0.84 / 0.63 |
| | Q5 | 94.9% | 95.5% [94.5, 96.4] | 0.086 → 0.027 (×3.18) | 4.37e+03 | 1.00 / 1.00 |
| A, 4σ, two-sided (P = 6.33e-05) | plain MC (Wilson) | 93.5% | 97.3% [96.5, 98.0] | 4.244 → 1.248 (×3.40) | 1 | 1.00 / — |
| | Q0 | 6.1% | **48.4% [46.2, 50.7]** | 3.872 → 1.247 (×3.11) | 1 | 1.03 / 0.00 |
| | Q1 | 0.0% | **0.0% [0.0, 0.2]** | 0.500 → 0.500 (×1.00) | 6.22 | 0.50 / 0.50 |
| | Q1d | 0.7% | **6.2% [5.2, 7.4]** | 6.343 → 2.047 (×3.10) | 0.372 | 1.02 / 0.50 |
| | Q2 | 1.0% | **0.0% [0.0, 0.2]** | 0.502 → 0.501 (×1.00) | 6.22 | 0.50 / 0.50 |
| | Q3 | 91.3% | **92.3% [91.1, 93.5]** | 0.121 → 0.042 (×2.86) | 868 | 1.00 / 1.00 |
| | Q4 | 67.5% | **77.8% [75.9, 79.6]** | 1.515 → 0.428 (×3.54) | 8.52 | 1.00 / 0.92 |
| | Q5 | 94.0% | 95.2% [94.2, 96.1] | 0.072 → 0.023 (×3.19) | 3.08e+03 | 1.00 / 1.00 |
| B, 3σ, upper (P = 0.00135) | plain MC (Wilson) | 95.5% | 94.2% [93.1, 95.2] | 0.860 → 0.273 (×3.15) | 1 | 1.00 / — |
| | Q0 | 74.1% | 94.9% [93.8, 95.8] | 0.859 → 0.272 (×3.17) | 1.01 | 1.01 / 0.96 |
| | Q1 | 94.2% | 94.7% [93.6, 95.6] | 0.066 → 0.021 (×3.20) | 177 | 1.00 / 1.00 |
| | Q1d | 94.0% | 95.0% [93.9, 95.9] | 0.076 → 0.024 (×3.20) | 134 | 1.00 / 1.00 |
| | Q2 | 92.8% | 95.5% [94.4, 96.3] | 0.139 → 0.045 (×3.06) | 36.3 | 1.00 / 1.00 |
| | Q3 | 25.4% | **22.2% [20.4, 24.1]** | 1.392 → 0.933 (×1.49) | 0.0857 | 0.69 / 0.58 |
| | Q4 | 16.2% | **16.4% [14.8, 18.1]** | 1.277 → 1.213 (×1.05) | 0.0507 | 0.52 / 0.34 |
| | Q5 | 93.8% | 94.9% [93.8, 95.8] | 0.074 → 0.023 (×3.24) | 145 | 1.00 / 1.00 |

### Findings (N = 10,000)

1. **The guarantee intervals still cover 100% [99.8, 100] in all 10 conditions** and meet the §13 criterion. Mean widths shrank by
   about 1/3 (1/√10) for Hoeffding and by 1/4.6 to 1/9.8 for empirical Bernstein, which adapts to the variance and whose 1/N term
   fades at large N. They remain about 6 (3σ upper, Q1d) to 42 (4σ upper, Q0) times the target probability, so they are still not
   used to compare efficiency.
2. **Matched proposals (Q1, Q1d, Q2, Q5) shrink the relative RMSE by √10 (×3.06–3.24)**, as with a finite weight variance, and keep
   their efficiency (36–187 at 3σ, 1,300–5,900 at 4σ). Normal-approximation coverage is 94.9–95.5% for Q5 everywhere, and Q2 (upper)
   rose from 92–93% to 94.3–95.5%. **Q1 on upper events, however, covers 93.6–94.7%**; for model A at 3σ and 4σ the upper end of the
   Clopper-Pearson interval is 94.6%, slightly below nominal (94.2–95.5% at N = 1,000). Q1d at 4σ upper also falls just short (94.0% [92.8, 95.0]). The normal interval has no guarantee, and a
   larger N does not always bring it closer to 95%.
3. **A one-way Q on a two-sided event (Q1, Q2) still estimates 0.50 of the truth and covers 0% at N = 10,000.** The relative RMSE
   stays at 0.50 (×1.00): the estimator is unbiased, but the lower contribution stays practically unobserved with 10 times more paths,
   and no realistic sample size fixes it (reinterpreted on 2026-11-17). The defensive mixture (Q1d) rose from 23.8% to 93.7% at
   3σ two-sided but only from 0.7% to 6.2% at 4σ (median still 0.50 of the truth): a lower event is drawn with probability
   β × P(lower) ≈ 6×10⁻⁶, so it is rarely drawn even with 10,000 paths.
4. **On upper events Q3 and Q4 do not improve with 10 times more paths (Q3 62–66%, Q4 40–47%, model B 16–22%).** For model B,
   Q3 and Q4 average only 0.69 and 0.52 of the truth over 2,000 runs, and their relative RMSE barely shrinks (×1.49, ×1.05) — the
   behaviour of an infinite or very large weight variance, consistent with the N = 1,000 reading. Model A's upper Q3 shrank faster than
   √10 (×5.4–5.9) only because a few huge values dominated the RMSE at N = 1,000; its median stays at 0.90–0.93 of the truth and its
   coverage did not rise. Q3 on two-sided events stays usable at 92.3–94.0%.
5. **Q0 (Q = P) still matches plain MC** (efficiency 1.00–1.06, relative RMSE ×3.09–3.17). At 3σ every run now sees events and
   coverage is 94.8–94.9%; at 4σ 52–73% of runs still see none, and coverage is 27–48%. Over runs with an interval it is
   94.8–100%.
6. **Plain MC's Wilson interval covers 94.2–97.3% in all conditions**; 4σ two-sided, below nominal at N = 1,000 (93.5%), is 97.3%.

### Reproducing

```bash
OMP_NUM_THREADS=1 python3 -m tools.validation.coverage_experiment --reps 2000 --seed-base 20261101 \
  --scenarios $(python3 -m tools.validation.coverage_experiment --list | grep -o '^is_final_[^:]*_n1000') \
  --output-dir artifacts/coverage_final_n1000
```

N = 10,000 runs one condition at a time, so an interruption loses at most one condition (about 1 hour with 28 workers):

```bash
for name in $(python3 -m tools.validation.coverage_experiment --list | grep -o '^is_final_[^:]*_n10000'); do
  [ -f "artifacts/coverage_final_n10000/$name/summary.json" ] && continue
  OMP_NUM_THREADS=1 python3 -m tools.validation.coverage_experiment --reps 2000 --workers 28 --seed-base 20270101 \
    --scenarios "$name" --output-dir "artifacts/coverage_final_n10000/$name"
done
```

### Limitations

- A path takes 1.7–3.3 ms at N = 10,000 (28 workers); the 35 conditions took about 34 hours in total.
- Only A and B have a truth. Models C and D (U-turn) are compared with reference MC (`tools/validation/compare_to_reference.py`).
- Each Q is the single candidate chosen by the pilot. The Q3/Q4 results describe this tuning, not state-dependent means or Student-t in general.

## Further validation on targets with a known truth (2026-11-17)

Methods that had not been checked yet were checked on two targets whose truth is known: FT4D, self-normalized IS, the weighted sequential decision and GP exploration. The same run also checked DKW at other quantiles and the whole distribution-function band. All conditions were fixed before the run.

- Finite two-state target [targets/two_state/](../../targets/two_state/): Y is Bernoulli(p) under P and Bernoulli(q) under Q. The weight takes two values, p/q and (1−p)/(1−q).
- Known region [targets/known_region/](../../targets/known_region/): in [−1, 1]², the half-plane x1 + x2 ≥ 0 and the circle with center (0.2, −0.2) and radius 0.2.

### Method

- Tool: `tools/validation/ch6_pending/` (entry point `run.py`). Every item goes through the production code:
  - `ImportanceSamplingRunner`;
  - the self-normalized IS and weighted sequential evaluation;
  - the unchanged three-stage GP exploration;
  - `FT4DCalculator`;
  - the DKW stopping-rule classes, built with only the quantile q changed.
- Each result is compared with a separate calculation that does not use the code under test: finite sums, stopping probabilities by the (n, K_n) recursion, exact binomial tails, the Kolmogorov distribution (`scipy.stats.kstwo`), set enumeration and the analytic regions.
- Repetitions: 100 per GP condition and 2,000 per condition otherwise. The run had 40,400 repetitions in total and took about 7 hours on 30 workers (commit `a9e9e10`, `artifacts/ch6_pending_20261117/`). Each item has its own seed range. Brackets give the 95% Clopper–Pearson interval of the rate itself.

### Results

| Item | Condition | Result | Truth (independent calculation) |
|---|---|---|---|
| FT4D set calculation | overlap, disjoint, inclusion, composite tree | every rate with sets matches; rate-only min is always an upper bound | set enumeration |
| FT4D recognition test | r0 = 0.9, ε = 0.025, 3 events, δ = 0.05 | n = 3830, threshold 3543 | same |
| 〃 | true r = 0.925 | pass rate 49.25% [47.04, 51.47] | 50.96% |
| 〃 | true r = 0.899 / 0.95 | 0/2000 / 2000/2000 | 1.4×10⁻⁸ / ≈ 1 |
| Self-normalized IS | p = 0.01, q = 0.1, N = 1,000 | coverage 94.40% [93.30, 95.37] | 94.44% |
| Weighted sequential decision | q = 0.5, W = 2, hypotheses ≤ 0.1 / ≥ 0.3, δ = 0.05, cap 20,000 | p = 0.05: the null was correctly accepted in every run (median 18,699 samples). p = 0.1, 0.2, 0.3: every run undecided. p = 0.5: the alternative was correctly accepted in every run (median 852). The interval never missed the truth at any look | same (median stopping counts also match) |
| IS stopped by normal-approximation width | p = 0.01, q = 0.1, full width 0.01 | coverage at stop 74.40% [72.43, 76.30] (after the zero-variance fix; 73.75% before) | no guarantee (the interval computation matched in every run) |
| Whole DKW band | n = 4612 (k = 1) | band contains the distribution function 94.40% [93.30, 95.37] | 95.07% |
| 〃 | n = 4700 (k = 1) | 95.25% [94.22, 96.14] | 95.07% |
| 〃 | n = 5985 (k = 3, δ/3) | 98.45% [97.81, 98.94] | 98.36% |
| DKW at other quantiles | Exp(1), fixed n = 1,000, u = 0.5 / 0.95 | 99.35% / 100% | ≥ 95% |
| 〃 | fixed n = 500, u = 0.95 | 100% (upper end +∞ in every run) | ≥ 95% |
| 〃 | sequential (width 0.3), u = 0.5 | 100% (median 1,690 samples / stagewise 800) | ≥ 95% |

GP exploration was compared with a uniform choice of the same number of points and the same fitting rule. The predicted region is where the GP mean is above 0.5, on a 201 × 201 grid.

| Region | Budget | Mean IoU (GP / uniform) | Mean boundary distance (GP / uniform) | Discovery rate (GP / uniform) |
|---|---|---|---|---|
| half-plane | 100 | 0.881 / 0.925 | 0.109 / 0.063 | 100% / 100% |
| half-plane | 200 | 0.906 / 0.953 | 0.106 / 0.034 | 100% / 100% |
| circle | 100 | 0.770 / 0.499 | 0.023 / 0.050 | 95% / 98% |
| circle | 200 | 0.873 / 0.664 | 0.012 / 0.032 | 100% / 100% |

### Findings

1. **A rounding defect in self-normalized IS was fixed.**
   - The comparison with the finite sum failed only when every sample was an event (k = N). The normalized weights were rounded one by one before being summed. The estimate became 1.0000000000000007 and lost its interval.
   - The estimate is now one division: (sum of weight × value) / (sum of weights) (commit `a9e9e10`). It always stays in [0, 1].
   - In a test with random weights, the old form left [0, 1] 3,733 times and the new form 0 times (`artifacts/ch6_snis_fix_20261117/`).
   - The 284 PRISM self-normalized IS results of 2026-10-09 never hit this case.
2. Self-normalized IS had a bias of 7.6×10⁻⁵ in the repetitions. The exact value is 9.9×10⁻⁶, so the gap is 2.8 standard errors.
   - The cause is the mean event count of these 2,000 runs: 100.60, against an expected 100.
   - Given the event count, the estimate matched exactly, and the event counts were reproduced exactly from the seeds.
   - 20,000 new runs with other seeds gave a mean of 99.93.
   - The gap is therefore chance.
3. The weighted sequential decision kept its guarantee. Its outcomes and stopping-count distribution matched the exact calculation. However, the Hoeffding radius with weight bound W = 2 is conservative. Within the 20,000-sample cap, the hypothesis boundaries (0.1, 0.3) and the value between them (0.2) are never decided.
4. **Stopping on the normal-approximation width does not replace a guaranteed method.**
   - Runs whose estimate is below the truth also have a smaller estimated variance, so they stop early. Coverage was 58% in runs that stopped with the estimate below the truth and 96% in the other runs.
   - A sequential rule that sets the width from the sample variance has only an asymptotic coverage guarantee (Chow and Robbins 1965; Glynn and Whitt 1992). Its finite-sample coverage is known to fall below nominal (Singham and Schruben 2012; Singham 2014). This result agrees.
   - The known remedies (a larger initial sample, a positive term added to the width) change the method, so they were not added.
5. **(Fixed) Equal contributions gave a zero-width interval.**
   - In the run before the fix, 13 of the 2,000 runs had two events as their first two samples. The contributions were equal, so the sample variance was 0 and the run stopped at n = 2 with a zero-width interval. Self-normalized IS likewise gave the interval (1, 1) when every sample was an event.
   - Zero variance carries no information about the error, just like no observed event. Both ordinary and self-normalized IS now report the point estimate without an interval in this case (commit `34bc789`), so a width stop keeps sampling.
   - Rerun with the same seeds, only those 13 runs changed: they stopped after 108–180 samples and all covered. Coverage went from 73.75% to 74.40% and RMSE from 0.0082 to 0.0038 (`artifacts/ch6_is4w_zero_variance_fix_20261117/`). The finite-sum check of self-normalized IS matched for every k under the new rule.
   - With continuous weights (AWSIM, SDE), all contributions are equal only when there is no event, so existing results are unaffected.
6. DKW kept its guarantee for the whole distribution-function band and at quantiles other than the 5% point. The band coverage matches the exact Kolmogorov value. It is close to 95% because the DKW constant is nearly tight for large n.
7. Whether GP exploration helps depends on the region.
   - It found the boundary of the small circle well.
   - On the large half-plane it was worse than the uniform choice and varied more from run to run (5% point of IoU 0.48 at budget 100).

### Reproducing

```bash
OMP_NUM_THREADS=1 python3 -m tools.validation.ch6_pending.run --workers 30 \
  --output-dir artifacts/ch6_pending
```

`--pilot 3` (any count) runs each condition that many times to estimate the cost; `--items` selects items. A stopped run continues from `runs.jsonl` when given the same command. The results are saved to:

- `summary.json`: the aggregated repetitions;
- `independent_checks.json`: the independent calculations;
- `p1_tables.json`: re-aggregation of the existing per-run records;
- `runs_<item>.csv`: the per-run records of each item.

### Limitations

- The targets are simple ones whose truth has a formula. The checks cover the methods' computation and guarantees, not performance on real targets.
- Where the error probability is tiny (an FT4D false pass, non-coverage of the weighted sequential interval), 0/2,000 does not by itself show that rare errors are absent. Those probabilities were checked by exact calculation.
- GP has 100 runs per condition, with only two shapes and two budgets.

### References

- Y. S. Chow, H. Robbins. On the Asymptotic Theory of Fixed-Width Sequential Confidence Intervals for the Mean. *The Annals of Mathematical Statistics* 36(2):457–462, 1965. doi:10.1214/aoms/1177700156
- P. W. Glynn, W. Whitt. The Asymptotic Validity of Sequential Stopping Rules for Stochastic Simulations. *The Annals of Applied Probability* 2(1):180–198, 1992. doi:10.1214/aoap/1177005777
- D. I. Singham, L. W. Schruben. Finite-Sample Performance of Absolute Precision Stopping Rules. *INFORMS Journal on Computing* 24(4):624–635, 2012. doi:10.1287/ijoc.1110.0471
- D. I. Singham. Selecting Stopping Rules for Confidence Interval Procedures. *ACM Transactions on Modeling and Computer Simulation* 24(3):18, 2014. doi:10.1145/2627734
- J. Wu, R. Kawai. Stopping Rules for Monte Carlo Methods: A Review. arXiv:2510.22688 [stat.ME], 2025 (version 3, 2026).
