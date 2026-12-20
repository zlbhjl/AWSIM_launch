# AWSIM Adaptive Safety Testing Framework

A generic statistical verification framework that runs the system under test directly and evaluates the results statistically
(AWSIM + Autoware, ODE/SDE models, PRISM, and image recognition with BBSL).
**[English version below ↓](#english)** ｜ 日本語版はこの下にあります。

検証対象を確率モデルへ抽象化せずに直接実行し、その結果を統計的に評価する、汎用の統計的検証フレームワークです。
**シミュレータ (対象の実行)・判定器・統計評価を分離**し、対象ごとに変わる部分 (`targets/`、`verifiers/`) だけを
差し替えて、シミュレーション管理・コンテナでの並列実行・統計評価 (二項信頼区間・DKW・SPRT・EBStop) を共通に使います。

- 標準構成として、マルコフ連鎖 (PRISM) とLTL判定器 (Maude) による従来型の統計的モデル検査をそのまま実行できます。
- 差し替えにより、Autoware + AWSIM の自動運転 AI や、YOLO + BBSL の画像認識 AI も同じ枠組みで評価できます。
- 実行環境 (OS、ライブラリ、Autoware のバージョンなど) の違いは対象ごとのコンテナに閉じ込めます。

| 対象 (`--target`) | 内容 | 必要な環境 |
|---|---|---|
| `awsim` | AWSIM + Autoware での走行シナリオ (U ターン、割り込み、回避、離脱、前方減速) | NVIDIA GPU、Docker |
| `dynamics` | AWSIM の U ターンと同じ入力を ODE/SDE で計算する連続ダイナミクスモデル | Python のみ |
| `prism` | PRISM の確率モデル (DTMC) の経路を Maude で判定 | Docker (CPU のみ) |
| `bbsl` | 画像認識の検証結果 ([BBSL-test](https://github.com/IOKENTOI/BBSL-test)) を FT4D で評価 | BBSL-test |
| `bernoulli` | 真の確率・分位点・平均が分かる最小の対象 (統計評価の検証と、拡張の例) | Python のみ |

## 特徴

- **統計的な停止基準**: 二項信頼区間 (Wilson / Clopper-Pearson、anytime-valid オプション)、
  DKW 不等式による分位点評価 (段階的な alpha-spending)、SPRT、Empirical Bernstein Stopping。
  必要な精度に達した時点で実験を止めます。
- **適応的な探索**: ガウス過程回帰で衝突境界を学習し、不確実な領域や境界付近を重点的に試す探索モード
  (`explore`、`boundary_gap`、`jama_edge`、`ttc_edge`、`worst_ttc` など)。
- **分散実行**: Ray のタスクキューで複数台の worker container にケースを配り、結果を 1 つの dataset に集約します。
  worker の停止、GPU の異常、trace の遅延を検出して自動で復旧します。
- **再現性**: すべての標本に seed・入力分布・実行時の metadata を記録します。既存の dataset のケースを
  別の Autoware バージョンで再実行する `replay` モードがあります。
- **判定と指標**: Maude による形式的な判定 (衝突・TTC) と、trace から計算する連続値の指標
  (`min_ttc`、`min_distance` など)、JAMA の物理モデルによる理論値を同時に記録します。
- **重点サンプリング (固定P・固定Q)**: 評価したい分布 P を固定したまま、人間が設定した提案分布 Q で標本を生成し、
  P/Q の重みを記録します (PRISM の遷移確率、ODE/SDE の入力とノイズ経路、AWSIM の速度入力)。
  通常の P 標本と同じ標本数で、推定値・ESS・区間幅・最大重みを比較できます。
- **FT4D**: データセットに対する故障木解析と統計的検定に基づく信頼度評価 (`verification_core/ft4d`、[Aoki et al., PRDC 2020](https://doi.org/10.1109/PRDC50213.2020.00021))。

## 関連ツールとの違い

従来の統計的モデル検査ツール (UPPAAL、PRISM、Storm など) は、対象をツールが扱える形式の確率モデルとして記述する必要があります。
AI を直接扱う研究 (DSMC [Gros et al., FORTE 2020]、PyDSMC [Gros et al., QEST+FORMATS 2025]、MoGym [Gros et al., CAV 2022]、
COOL-MC [Gross et al., SETTA 2022]) も、形式 MDP や Gymnasium API などの特定の環境・性質記述を前提とします。
このフレームワークは、対象・実行環境・判定条件の記述形式に依存する部分を分離し、それらを差し替えて
多様な対象に同じ統計評価を適用することを目指しています。

## アーキテクチャ

```text
run_orchestrator_cluster_v2.py ─ 司令塔 (Ray head)
  ├─ orchestration/   探索戦略・統計モード・停止判定 (検証対象に依存しない)
  ├─ evaluation/      統計計算 (binomial_ci, dkw, sprt, ebstop, gp_boundary, ft4d_service)
  └─ runtime/cluster/ worker container の起動・監視、TaskQueue / SharedStore actor
        │ Ray Client (TCP)
        ▼
run_worker_v2.py ─ 各 worker container 内
  └─ targets/<target>/  backend (実行) → result_interpreter (判定) → EvaluationRecord
```

検証対象ごとの実装は `targets/` にあり、共通のデータ型は `contracts/` で定義しています。
詳しくは [docs/architecture.md](docs/architecture.md) を参照してください。

## インストール

Python 3.10 以上が必要です。依存パッケージは `pyproject.toml` で管理しています。

```bash
git clone https://github.com/zlbhjl/AWSIM_launch.git
cd AWSIM_launch
python3 -m pip install .                     # numpy, pandas, scipy, scikit-learn
python3 -m pip install ".[cluster,plot]"     # 分散実行 (Ray)、可視化 (matplotlib)
```

| extra | 内容 |
|---|---|
| `cluster` | Ray による分散実行 |
| `maude` | Maude の Python binding (PRISM / AWSIM の判定) |
| `plot` | 可視化 (`tools/plot`) |
| `tools` | 運用補助 (`tools/maintenance`) |
| `test` | ユニットテスト |

`awsim` 対象を動かすには、さらに次の外部ツールが必要です。いずれもこのリポジトリには含まれていません。

| ツール | 入手先 | 既定の配置先 |
|---|---|---|
| AWSIM Labs | <https://github.com/duongtd23/AWSIM-Labs> | `~/awsim_labs` |
| Autoware | <https://github.com/autowarefoundation/autoware> (image の作り方は [docker/](docker/)) | container image |
| AW-Runtime-Monitor | <https://github.com/duongtd23/AW-Runtime-Monitor> | `~/AW-Runtime-Monitor` |
| AW-CheckerPy (Maude) | <https://github.com/duongtd23/AW-CheckerPy> | `~/aw-cheaker/Maude-3.5.1/AW-CheckerPy` |
| AWSIMScriptPy (シナリオ) | <https://github.com/zlbhjl/AWSIMScriptPy> | `~/AWSIMScriptPy` |

`AW_Kinematics_Extractor/` が参照する `*.maude` と `aw_checkerpy.py` は AW-CheckerPy から、
`docker/autoware_1.9.0_awsim.Dockerfile` が使う `docker/aw_monitor/` は AW-Runtime-Monitor から取得して配置してください。

## クイックスタート

### 1. GPU なしで試す (連続ダイナミクス)

AWSIM と同じ U ターン条件を ODE で計算します。1 件 1 秒未満で、追加のツールは不要です。

```bash
# 1件だけ計算する
python3 run_orchestrator_v2.py --target dynamics --case-kind uturn \
  --param dx0=15 --param ego_speed=36 --param npc_speed=18 \
  --output artifacts/dynamics/one.jsonl --dataset-csv artifacts/dynamics/one.csv

# 入力を一様分布から引き、衝突確率の 95% 信頼区間の幅が 0.1 になるまで続ける
python3 run_orchestrator_v2.py --target dynamics --case-kind uturn \
  --mode binomial_ci --binomial-target-width 0.1 --max-samples 1000 --seed 42 \
  --output artifacts/dynamics/stat.jsonl --dataset-csv artifacts/dynamics/stat.csv
```

統計レポートと停止理由は `artifacts/dynamics/stat.jsonl.summary.json` に保存されます。
詳しくは [docs/targets/dynamics.md](docs/targets/dynamics.md) を参照してください。

### 2. PRISM / Maude (CPU のみ)

PRISM のモデル検査で厳密な確率が計算できるため、統計手法の推定値を答え合わせできます。

```bash
docker build -f docker/prism-maude.Dockerfile -t awsim-launch/prism-maude:0.1.0 docker
docker run --rm -v "$PWD":/workspace:ro -w /workspace awsim-launch/prism-maude:0.1.0 \
  python3 -m apps.cli.prism_main --samples 20 --min-samples 10 \
  --output-root /tmp/prism --report /tmp/prism/report.json
```

PRISM による厳密な確率と、標本からの推定値 (二項信頼区間・DKW) が並べて表示されます。

クラスターでの実行と各統計モードの例は [docs/targets/prism.md](docs/targets/prism.md) を参照してください。

### 3. AWSIM + Autoware (GPU クラスター)

1. Autoware の container image を作ります ([docker/README_autoware_1.9.0.md](docker/README_autoware_1.9.0.md) など)。
2. ノードの IP・ユーザー・container 名を [redis_cluster/cluster_config.py](redis_cluster/cluster_config.py) に書きます。
3. 司令塔のマシンで実行します。

```bash
python3 run_orchestrator_cluster_v2.py \
  --case-kind uturn \
  --mode binomial_ci --binomial-target c_collision \
  --binomial-method clopper-pearson --binomial-confidence 0.95 --binomial-target-width 0.02 \
  --container-profile autoware190_ekfdiagfix --scenario-profile autoware171 \
  --headless \
  --output ~/simulation_traces/uturn_records.jsonl \
  --dataset-csv ~/simulation_traces/uturn_dataset.csv
```

> **注意**: worker container は必ず bridge network の `container_profile` (`autoware171`、`autoware180*`、
> `autoware190*`) で起動してください。host network で複数台の Autoware を動かすと、DDS のマルチキャストが
> LAN へ流れ、スイッチの storm-control でポートが停止されることがあります。
> 旧フレームの `master_orchestrator.py` は host network を使うため、通常は使いません ([docs/legacy.md](docs/legacy.md))。

自動復旧のオプション、Autoware のバージョンごとの profile、timeout の扱いなどは
[docs/cluster_operations.md](docs/cluster_operations.md) を参照してください。

## 統計モード

`--mode` で選びます。どれを使うべきかは [docs/statistical_method_selection.md](docs/statistical_method_selection.md) の決定木を参照してください。

| モード | 評価するもの | 停止条件 |
|---|---|---|
| `binomial_ci` | 0/1 指標 (`c_collision` など) の確率の信頼区間 | 区間幅が目標以下 |
| `sprt` | 確率が `p0` 以上か `p1` 以下かの仮説検定 | どちらかの仮説を採択 |
| `dkw_fixed` / `dkw` | 連続値 (`min_ttc` など) の分位点 | 指定数の標本後に 1 回 (保証あり) / 逐次 (早く止まるが近似) |
| `ebstop` | 有界な連続値の平均 (相対誤差) | 実測の分散に基づく区間が目標以下 |
| `replay` | 既存 dataset のケースの再実行 | 入力のケースを使い切る |
| `explore` ほか | 衝突境界の探索 (GP) | 探索戦略ごとの条件 (`--max-samples` など) |

統計的な保証についての注意:

- `binomial_ci` は既定で、標本が増えるたびに同じ信頼水準で区間を計算し直します。何度も確認すること自体による誤り率の増加を抑えるには、`--binomial-anytime-valid` を使います (必要な標本数は増えます)。
- 安全性の判断に使う確率の区間には、`--binomial-method clopper-pearson` を使ってください。Wilson は近似のため、真の確率が 0 や 1 に近いと実際のカバレッジが名目の水準を下回ることがあります。
- DKW 不等式の保証は、一様な標本だけ (`--dkw-pure-smc`、または過去の探索データを引き継がない新規実行) なら、次の両方で成り立ちます。
  - `--mode dkw_fixed`: `--max-samples` 個そろった時点で 1 回だけ評価します。標本数は事前に n ≥ ln(2/δ)/(2ε²) で決めます (例: ε = 0.02、δ = 0.05 で n ≥ 4,611)。
  - `--mode dkw` (逐次): ステージ s の終わり (最初の b·s² 個がそろった時点。b は AWSIM の `DKW_BASE_SAMPLES` または `--prism-dkw-base-samples`) に 1 回だけ、誤り率 δ/2^s で評価します。誤り率の合計は δ 未満なので、どのステージで止まっても保証が成り立ちます。
- `--dkw-pure-smc` を付けないと、探索データを KDE で推定した重みで再利用するので、区間は近似になります。重みは、評価範囲の一様分布を標本と同じカーネルでならした密度と、標本の推定密度の比です。範囲の端の近くの行に重みが偏らないようにしています (2026-12-20)。各試行の取得条件の記録と、KDE 近似・独立標本の DKW の比較は [docs/targets/dynamics.md](docs/targets/dynamics.md) を参照してください。
- `--gp-batch-update` (実験的) を付けると、GP 探索は各組の結果がすべてそろってから次の組を選びます。結果の届く順によらず、同じ乱数種なら同じ点を選びます (模擬対象での比較は [results/validation/gp_batch_comparison_20261204/](results/validation/gp_batch_comparison_20261204/README.md)、日本語のみ)。GP の観測雑音分散は既定で 0.01 で、同じ入力でも成否が確率的に変わる Dynamics と PRISM の探索では 0.25 にしています (`ExplorationSpec.gp_noise_variance`)。
- 各評価の `diagnostics.guarantee` に、保証の種類 (`dkw` / `approximate_kde` / `none_mixed_samples`) が記録されます。
- `--stopping-rule` で、評価のタイミングと保証が明確な統計アルゴリズムを選べます (`binomial_ci_fixed_strict`、`binomial_ci_sequential_anytime`、`dkw_fixed_strict`、`dkw_sequential_anytime`、`dkw_sequential_stagewise`、`sprt_wald`、`ebstop_anytime`)。既定は今までどおりの動作 (`legacy`) です。IID 型の対象と PRISM の固定パラメータで使えます。
- 真の値が分かる対象で、各手法の被覆率を 2,000 回のくり返しで測りました。逐次の DKW は、区間の端の誤りとステージ内での毎回の評価のため 82.6〜85.9% で約束 (95%) を下回っていました。両方を直した後は 100% で、新しいルールもすべて約束を満たしました ([docs/validation/coverage.md](docs/validation/coverage.md))。
- `--stopping-rule` の DKW 規則では、`--max-samples` は帯を作る値の個数です。失敗した標本・値の出なかった標本は、その数だけ次の番号の新しい標本で置き換えます (上限は `--max-issued-samples`、既定は `--max-samples` の 1.1 倍)。置き換えるかどうかは失敗の数だけで決め、値は見ません (2026-11-08。修正前は、未解決の標本が 1 つでもあると `dkw_fixed_strict` が判定を出さずに待ち続けていました)。
- 正解が式で分かる対象 (`targets/two_state`、`targets/known_region`) で、FT4D、自己正規化 IS、重み付き逐次判定、DKW の帯全体と別の分位点、GP 探索も確かめました (2026-11-17、[docs/validation/coverage.md](docs/validation/coverage.md)、個票は [results/validation/](results/validation/))。この照合で、重点サンプリングの評価の 2 つの不具合 (自己正規化 IS の丸めで推定値が 1 を超える、寄与が全て等しいと幅 0 の区間を出す) が見つかり、直しました ([docs/importance_sampling.md](docs/importance_sampling.md) の 8.)。正規近似の幅で止める `importance_width` は保証がなく、被覆率は 74.4% でした。保証が必要なら `weighted_sequential` を使います。

### 重点サンプリング

稀な事象の確率推定には、統計モードとは別の CLI (`apps.cli.prism_importance_main`、`apps.cli.dynamics_importance_main`、
`apps.cli.awsim_importance_main`) で、固定した Q による重み付き標本と通常の P 標本を比較できます。
Q の自動更新や逐次停止は扱いません。`dynamics_schema_version: 2` のプランでは、真の確率が式で分かるスカラー OU モデルも
同じ CLI で実行でき、manifest による再開と完了の確認を行います。入口は対象によらず `python3 -m apps.cli.importance_main` で、プランの `target:` が対象を決めます。使い方は [docs/importance_sampling.md](docs/importance_sampling.md) を参照してください。

```bash
# ODE: 人手で設定した Q4 と通常の P を、それぞれ 1000 標本で比較する
python3 -m apps.cli.dynamics_importance_main \
  --sampling-plan configs/dynamics_importance_q4.yaml \
  --output-root artifacts/dynamics_importance_q4 \
  --max-samples 1000 --sampling-seed 20261011
```

## 適用例

性質の異なる 3 種類の対象に、同じ統計評価を適用しています。

| 対象 | 判定器 | 評価の例 |
|---|---|---|
| Autoware + AWSIM (自動運転 AI) | AW-Checker (LTL) | U ターンなどのシナリオでの衝突確率 ([Tran et al., 2025] の実験を、このフレームワーク上で再現) |
| YOLO + KITTI + ノイズ生成 (画像認識 AI) | BBSL | ノイズ (雨・遮蔽・ぼかし) による危険の見逃し確率と、FT4D による全体のリスク評価 |
| PRISM (マルコフ連鎖) | Maude (LTL) | DTMC の故障確率の推定と、モデル検査による厳密値との比較 |

## 出力

| ファイル | 内容 |
|---|---|
| `--output` (JSONL) | 標本ごとの `EvaluationRecord` (入力、判定、指標、実行時の metadata) |
| `--dataset-csv` | 同じ内容を 1 行 1 標本の表にしたもの。統計モードの再開にも使います |
| `<output>.summary.json` | 統計モードの最終レポート (推定値、区間、停止理由、seed) |
| `~/simulation_traces_sim_worker_*` (各ノード) | AWSIM の trace JSON、動画、`awsim.log`、`autoware.log` |

`status` が `success` の行だけが統計に使われます。`timeout`、`execution_error`、`analysis_error` の行は記録されますが、標本には入りません。

## テスト

```bash
python3 -m pip install ".[test]"
python3 -m pytest
```

ROS・AWSIM・GPU は不要です。AW-CheckerPy や AW-Runtime-Monitor が必要なテストは、それらが無い環境では skip されます。

## 既知の制約

- container 内のユーザー名とパス (`/home/passd`) が、container profile とコードに固定されています。
- 校正済みの ODE パラメータは Autoware 1.7.1 用だけです。
- 使い方の主な文書は、日本語の下に英語版があります。設計書と実験の記録は日本語だけです (文書一覧の「日本語のみ」)。

## 文書

| 文書 | 内容 |
|---|---|
| [docs/architecture.md](docs/architecture.md) | ディレクトリ構成、分散実行のデータフロー、エラー処理 |
| [docs/cluster_operations.md](docs/cluster_operations.md) | AWSIM クラスターの運用 (container profile、自動復旧、timeout、監視、可視化) |
| [docs/autoware_versions.md](docs/autoware_versions.md) | Autoware 1.8.0 / 1.9.0 の既知事項 (EKF 診断による誤 MRM) |
| [docs/scenario_authoring.md](docs/scenario_authoring.md) | AWSIM シナリオの追加方法と調整 |
| [docs/extending.md](docs/extending.md) | 検証対象・判定器・統計手法の追加方法 (例: `bernoulli`) |
| [docs/validation/coverage.md](docs/validation/coverage.md) | 統計評価の被覆率の検証 (真の値が分かる対象で) |
| [docs/validation/gp_spurious_boundary_ou.md](docs/validation/gp_spurious_boundary_ou.md) | GP が境界のない場所を選ぶ現象の記録と切り分け (日本語のみ) |
| [docs/targets/dynamics.md](docs/targets/dynamics.md) | ODE/SDE 対象、AWSIM との比較、校正 |
| [docs/targets/prism.md](docs/targets/prism.md) | PRISM / Maude 対象 |
| [docs/targets/bbsl_ft4d.md](docs/targets/bbsl_ft4d.md) | BBSL / FT4D 連携 |
| [docs/statistical_method_selection.md](docs/statistical_method_selection.md) | 統計手法の選び方 |
| [docs/importance_sampling.md](docs/importance_sampling.md) | 重点サンプリング (固定P・固定Q) の使い方 |
| [docs/importance_sampling_design.md](docs/importance_sampling_design.md)、[docs/awsim_importance_sampling_design.md](docs/awsim_importance_sampling_design.md) | 重点サンプリングの設計 (日本語のみ) |
| [docs/sde_importance_sampling_plan.md](docs/sde_importance_sampling_plan.md) | SDE 重点サンプリングの実装計画と進捗 (日本語のみ) |
| [docs/experiments/autoware_version_replay.md](docs/experiments/autoware_version_replay.md) | Autoware 1.7.1 / 1.8.0 / 1.9.0 の比較実験の記録 (日本語のみ) |
| [docs/network_storm_control_guide.md](docs/network_storm_control_guide.md) | DDS と storm-control の対策 |
| [docs/legacy.md](docs/legacy.md) | 旧フレームのコマンド (通常は使わない、日本語のみ) |
| [docs/refactor_design.md](docs/refactor_design.md)、[docs/implementation_rules.md](docs/implementation_rules.md) | 設計方針と実装ルール (日本語のみ) |

## 引用

このソフトウェアを引用する場合は [CITATION.cff](CITATION.cff) を参照してください (GitHub の「Cite this repository」からも取得できます)。
FT4D による評価を使う場合は、次の論文も引用してください。

> Toshiaki Aoki, Daisuke Kawakami, Nobuo Chida, Takashi Tomita. Dataset Fault Tree Analysis for Systematic Evaluation of
> Machine Learning Systems. In *2020 IEEE 25th Pacific Rim International Symposium on Dependable Computing (PRDC)*,
> pp. 100–109, 2020. doi:[10.1109/PRDC50213.2020.00021](https://doi.org/10.1109/PRDC50213.2020.00021)

## 関連文献

- AW-Checker (AWSIM の trace に対する LTL 判定): D. D. Tran, T. Tomita, T. Aoki. Safety Analysis of Autonomous Driving Systems:
  A Simulation-Based Runtime Verification Approach. *IEEE Transactions on Reliability*, 74(4):4574–4588, 2025.
  doi:[10.1109/TR.2025.3561455](https://doi.org/10.1109/TR.2025.3561455)
- BBSL (画像認識の形式仕様記述言語と仕様ベーステスト): K. Tanaka, T. Aoki, T. Tomita, D. Kawakami, N. Chida.
  Specification-Based Testing of the Image-Recognition Performance of Automated Driving Systems.
  *IEEE Access*, 13:6321–6349, 2025. doi:[10.1109/ACCESS.2024.3516082](https://doi.org/10.1109/ACCESS.2024.3516082)
  (初出: K. Tanaka et al. Specification Based Testing of Object Detection for Automated Driving Systems via BBSL. *ENASE 2023*, pp. 250–261.)
- DSMC: T. P. Gros et al. Deep Statistical Model Checking. *FORTE 2020*, LNCS 12136, pp. 96–114. doi:[10.1007/978-3-030-50086-3_6](https://doi.org/10.1007/978-3-030-50086-3_6)
- PyDSMC: T. P. Gros et al. PyDSMC: Statistical Model Checking for Neural Agents Using the Gymnasium Interface.
  *QEST+FORMATS 2025*, LNCS 16143, pp. 134–156. doi:[10.1007/978-3-032-05792-1_8](https://doi.org/10.1007/978-3-032-05792-1_8)
- MoGym: T. P. Gros et al. MoGym: Using Formal Models for Training and Verifying Decision-making Agents. *CAV 2022*,
  LNCS 13372, pp. 430–443. doi:[10.1007/978-3-031-13188-2_21](https://doi.org/10.1007/978-3-031-13188-2_21)
- COOL-MC: D. Gross et al. COOL-MC: A Comprehensive Tool for Reinforcement Learning and Model Checking. *SETTA 2022*,
  LNCS 13649, pp. 41–49. doi:[10.1007/978-3-031-21213-0_3](https://doi.org/10.1007/978-3-031-21213-0_3)

## 謝辞

本研究は、JST 戦略的創造研究推進事業 CREST「次世代車載基盤システムのための形式手法と検証ツールの創出」の支援を受けて実施しました。

## ライセンス

[Apache License 2.0](LICENSE)。外部ツールについては [NOTICE](NOTICE) を参照してください。

---

<a id="english"></a>

# English

AWSIM Adaptive Safety Testing Framework is a generic statistical verification framework. Instead of abstracting the system under
test into a probabilistic model, it **runs the system directly and evaluates the results statistically**. The simulator (execution of
the target), the judge, and the statistical evaluation are separated: only the target-specific parts (`targets/`, `verifiers/`) are
replaced, while simulation management, parallel execution in containers, and statistical evaluation (binomial confidence intervals,
DKW, SPRT, EBStop) are shared.

- The standard configuration runs classical statistical model checking with Markov chains (PRISM) and an LTL judge (Maude).
- By replacing the target-specific parts, the same framework evaluates an automated-driving AI with Autoware + AWSIM and an
  image-recognition AI with YOLO + BBSL.
- Differences in the execution environment (OS, libraries, Autoware versions) are isolated in per-target containers.

| Target (`--target`) | Description | Requirements |
|---|---|---|
| `awsim` | Driving scenarios on AWSIM + Autoware (U-turn, cut-in, swerve, cut-out, deceleration) | NVIDIA GPU, Docker |
| `dynamics` | Continuous dynamics (ODE/SDE) with the same inputs as the AWSIM U-turn scenario | Python only |
| `prism` | Paths of a PRISM probabilistic model (DTMC) judged by Maude | Docker (CPU only) |
| `bbsl` | Evaluates image-recognition test results ([BBSL-test](https://github.com/IOKENTOI/BBSL-test)) with FT4D | BBSL-test |
| `bernoulli` | A minimal target with exactly known probability, quantile, and mean (for validating the statistics and as an extension example) | Python only |

## Features

- **Statistical stopping rules**: binomial confidence intervals (Wilson / Clopper-Pearson, with an anytime-valid option), quantile
  intervals with the DKW inequality, SPRT, and Empirical Bernstein Stopping. Experiments stop once the required precision is reached.
- **Adaptive exploration**: exploration modes that learn the collision boundary with Gaussian process regression and focus on
  uncertain regions and the boundary (`explore`, `boundary_gap`, `jama_edge`, `ttc_edge`, `worst_ttc`, and others).
- **Distributed execution**: a Ray task queue distributes cases to worker containers on several machines and gathers the results into
  one dataset. Stopped workers, GPU failures, and late traces are detected and recovered automatically.
- **Reproducibility**: every sample records its seed, input distribution, and runtime metadata. The `replay` mode re-runs the cases of
  an existing dataset on another Autoware version.
- **Judgments and metrics**: formal judgments with Maude (collision, TTC), continuous metrics computed from traces (`min_ttc`,
  `min_distance`, and others), and theoretical values from the JAMA physical model are recorded together.
- **Importance sampling (fixed P, fixed Q)**: samples are generated from a human-specified proposal distribution Q while the target
  distribution P stays fixed, and P/Q weights are recorded (PRISM transition probabilities, ODE/SDE inputs and noise paths, AWSIM speed
  inputs). Estimates, ESS, interval widths, and maximum weights can be compared with ordinary P samples of the same size.
- **FT4D**: confidence evaluation based on fault tree analysis over datasets and statistical testing (`verification_core/ft4d`,
  [Aoki et al., PRDC 2020](https://doi.org/10.1109/PRDC50213.2020.00021)).

## Related tools

Conventional statistical model checkers (UPPAAL, PRISM, Storm, and others) require the target to be written as a probabilistic model
the tool accepts. Work that handles AI directly (DSMC [Gros et al., FORTE 2020], PyDSMC [Gros et al., QEST+FORMATS 2025], MoGym
[Gros et al., CAV 2022], COOL-MC [Gross et al., SETTA 2022]) also assumes specific environments and property languages, such as formal
MDPs or the Gymnasium API. This framework separates the parts that depend on the target, the execution environment, and the
property language, and replaces them to apply the same statistical evaluation to diverse targets.

## Architecture

```text
run_orchestrator_cluster_v2.py ─ orchestrator (Ray head)
  ├─ orchestration/   exploration strategies, statistical modes, stopping decisions (target-independent)
  ├─ evaluation/      statistics (binomial_ci, dkw, sprt, ebstop, gp_boundary, ft4d_service)
  └─ runtime/cluster/ starting and monitoring worker containers, TaskQueue / SharedStore actors
        │ Ray Client (TCP)
        ▼
run_worker_v2.py ─ inside each worker container
  └─ targets/<target>/  backend (execution) → result_interpreter (judgment) → EvaluationRecord
```

Target-specific code lives in `targets/`, and the shared data types are defined in `contracts/`.
See [docs/architecture.md](docs/architecture.md) for details.

## Installation

Python 3.10 or later is required. Dependencies are managed in `pyproject.toml`.

```bash
git clone https://github.com/zlbhjl/AWSIM_launch.git
cd AWSIM_launch
python3 -m pip install .                     # numpy, pandas, scipy, scikit-learn
python3 -m pip install ".[cluster,plot]"     # distributed execution (Ray), plotting (matplotlib)
```

| extra | Contents |
|---|---|
| `cluster` | Distributed execution with Ray |
| `maude` | Python binding for Maude (PRISM / AWSIM judgments) |
| `plot` | Plotting (`tools/plot`) |
| `tools` | Operations helpers (`tools/maintenance`) |
| `test` | Unit tests |

The `awsim` target also needs the following external tools. None of them are included in this repository.

| Tool | Source | Default location |
|---|---|---|
| AWSIM Labs | <https://github.com/duongtd23/AWSIM-Labs> | `~/awsim_labs` |
| Autoware | <https://github.com/autowarefoundation/autoware> (see [docker/](docker/) for building images) | container image |
| AW-Runtime-Monitor | <https://github.com/duongtd23/AW-Runtime-Monitor> | `~/AW-Runtime-Monitor` |
| AW-CheckerPy (Maude) | <https://github.com/duongtd23/AW-CheckerPy> | `~/aw-cheaker/Maude-3.5.1/AW-CheckerPy` |
| AWSIMScriptPy (scenarios) | <https://github.com/zlbhjl/AWSIMScriptPy> | `~/AWSIMScriptPy` |

Get the `*.maude` files and `aw_checkerpy.py` used by `AW_Kinematics_Extractor/` from AW-CheckerPy, and the `docker/aw_monitor/`
package used by `docker/autoware_1.9.0_awsim.Dockerfile` from AW-Runtime-Monitor.

## Quick start

### 1. Without a GPU (continuous dynamics)

Computes the same U-turn conditions as AWSIM with an ODE. Each case takes less than a second and needs no extra tools.

```bash
# Compute a single case
python3 run_orchestrator_v2.py --target dynamics --case-kind uturn \
  --param dx0=15 --param ego_speed=36 --param npc_speed=18 \
  --output artifacts/dynamics/one.jsonl --dataset-csv artifacts/dynamics/one.csv

# Draw inputs uniformly and continue until the 95% confidence interval of the collision probability is 0.1 wide
python3 run_orchestrator_v2.py --target dynamics --case-kind uturn \
  --mode binomial_ci --binomial-target-width 0.1 --max-samples 1000 --seed 42 \
  --output artifacts/dynamics/stat.jsonl --dataset-csv artifacts/dynamics/stat.csv
```

The statistical report and the stop reason are saved in `artifacts/dynamics/stat.jsonl.summary.json`.
See [docs/targets/dynamics.md](docs/targets/dynamics.md) for details.

### 2. PRISM / Maude (CPU only)

PRISM model checking computes exact probabilities, so the estimates of the statistical methods can be checked against them.

```bash
docker build -f docker/prism-maude.Dockerfile -t awsim-launch/prism-maude:0.1.0 docker
docker run --rm -v "$PWD":/workspace:ro -w /workspace awsim-launch/prism-maude:0.1.0 \
  python3 -m apps.cli.prism_main --samples 20 --min-samples 10 \
  --output-root /tmp/prism --report /tmp/prism/report.json
```

The exact probability from PRISM and the estimates from samples (binomial confidence interval, DKW) are shown side by side.

See [docs/targets/prism.md](docs/targets/prism.md) for cluster runs and examples of each statistical mode.

### 3. AWSIM + Autoware (GPU cluster)

1. Build the Autoware container images (for example, [docker/README_autoware_1.9.0.md](docker/README_autoware_1.9.0.md)).
2. Write the IP addresses, users, and container names of the nodes in [redis_cluster/cluster_config.py](redis_cluster/cluster_config.py).
3. Run on the orchestrator machine:

```bash
python3 run_orchestrator_cluster_v2.py \
  --case-kind uturn \
  --mode binomial_ci --binomial-target c_collision \
  --binomial-method clopper-pearson --binomial-confidence 0.95 --binomial-target-width 0.02 \
  --container-profile autoware190_ekfdiagfix --scenario-profile autoware171 \
  --headless \
  --output ~/simulation_traces/uturn_records.jsonl \
  --dataset-csv ~/simulation_traces/uturn_dataset.csv
```

> **Note**: always start worker containers with a bridge-network `container_profile` (`autoware171`, `autoware180*`, `autoware190*`).
> Running several Autoware instances on the host network sends DDS multicast traffic to the LAN, and switches may shut the ports down
> with storm control. The legacy `master_orchestrator.py` uses the host network and should not normally be used ([docs/legacy.md](docs/legacy.md)).

See [docs/cluster_operations.md](docs/cluster_operations.md) for automatic recovery options, profiles for each Autoware version,
timeout handling, and more.

## Statistical modes

Select a mode with `--mode`. See the decision tree in [docs/statistical_method_selection.md](docs/statistical_method_selection.md)
to choose one.

| Mode | What it evaluates | Stopping condition |
|---|---|---|
| `binomial_ci` | Confidence interval of the probability of a 0/1 metric (such as `c_collision`) | Interval width at or below the target |
| `sprt` | Hypothesis test of whether the probability is at least `p0` or at most `p1` | One hypothesis is accepted |
| `dkw_fixed` / `dkw` | Quantiles of a continuous metric (such as `min_ttc`) | Once after a fixed number of samples (guaranteed) / sequential (stops early, approximate) |
| `ebstop` | Mean of a bounded continuous metric (relative error) | Interval based on the observed variance at or below the target |
| `replay` | Re-running the cases of an existing dataset | All input cases are used |
| `explore` and others | Exploring the collision boundary (GP) | Strategy-specific conditions (such as `--max-samples`) |

Notes on statistical guarantees:

- By default, `binomial_ci` recomputes the interval at the same confidence level each time a sample is added. To bound the error rate
  inflated by these repeated checks, use `--binomial-anytime-valid` (it needs more samples).
- For intervals used in safety decisions, use `--binomial-method clopper-pearson`. Wilson is an approximation, and its actual coverage
  can fall below the nominal level when the true probability is close to 0 or 1.
- With uniform samples only (`--dkw-pure-smc`, or a new run that does not carry over exploration data), the DKW inequality's guarantee
  holds in both modes:
  - `--mode dkw_fixed` evaluates once when `--max-samples` samples are in. Choose the sample size in advance with
    n ≥ ln(2/δ)/(2ε²) (for example, n ≥ 4,611 for ε = 0.02 and δ = 0.05).
  - `--mode dkw` (sequential) evaluates once at the end of each stage s (when the first b·s² samples are in; b is AWSIM's `DKW_BASE_SAMPLES` or `--prism-dkw-base-samples`) with error rate δ/2^s.
    The error rates add up to less than δ, so the guarantee holds at whatever stage the run stops.
- Without `--dkw-pure-smc`, exploration data is reused with weights estimated by KDE, and the interval is an approximation. The
  weight is the ratio of the uniform law on the evaluation range, smoothed with the same kernel as the samples, to the estimated
  density of the samples, so that rows near the edges of the range are not over-weighted (2026-12-20). See
  [docs/targets/dynamics.md](docs/targets/dynamics.md) for the record of how each trial was acquired and for the KDE approximation
  side by side with independent-sample DKW.
- With `--gp-batch-update` (experimental), the GP exploration chooses the next batch only after every result of the current batch
  is in. With the same seed it chooses the same points whatever the order in which results arrive (comparison on mock targets in
  [results/validation/gp_batch_comparison_20261204/](results/validation/gp_batch_comparison_20261204/README.md), Japanese only).
  The GP's observation-noise variance is 0.01 by default and 0.25 for the dynamics and PRISM exploration, whose outcome is random
  at a fixed input (`ExplorationSpec.gp_noise_variance`).
- Each evaluation records the kind of guarantee in `diagnostics.guarantee` (`dkw` / `approximate_kde` / `none_mixed_samples`).
- `--stopping-rule` selects a statistical algorithm with an explicit evaluation schedule and guarantee (`binomial_ci_fixed_strict`,
  `binomial_ci_sequential_anytime`, `dkw_fixed_strict`, `dkw_sequential_anytime`, `dkw_sequential_stagewise`, `sprt_wald`,
  `ebstop_anytime`). The default (`legacy`)
  keeps the current behavior. It works with IID-sampling targets and PRISM fixed parameters.
- The coverage of each method was measured with 2,000 repetitions on a target with known truth. Sequential DKW reached only
  82.6–85.9%, below the promised 95%, because of wrong interval ends and evaluation after every sample within a stage; after both
  fixes it reaches 100%, and all new rules met the promise ([docs/validation/coverage.md](docs/validation/coverage.md)).
- With the DKW rules of `--stopping-rule`, `--max-samples` is the number of values that build the band. Each failed sample, or
  sample without a value, is replaced by a new sample with the next index (at most `--max-issued-samples`, by default 1.1 times
  `--max-samples`). Whether to replace depends only on the number of failures, never on the values (2026-11-08; before the fix,
  `dkw_fixed_strict` waited forever without a verdict if even one sample stayed unresolved).
- FT4D, self-normalized IS, the weighted sequential decision, the whole DKW band and other quantiles, and GP exploration were also
  checked on targets whose truth has a formula (`targets/two_state`, `targets/known_region`; 2026-11-17,
  [docs/validation/coverage.md](docs/validation/coverage.md); per-run files in [results/validation/](results/validation/)).
  The checks found two defects in the importance-sampling evaluation, now fixed: rounding pushed the self-normalized estimate
  above 1, and equal contributions gave a zero-width interval ([docs/importance_sampling.md](docs/importance_sampling.md), 8.).
  `importance_width`, which stops on the normal-approximation width, has no guarantee; its coverage was 74.4%. Use
  `weighted_sequential` when a guarantee is needed.

### Importance sampling

To estimate the probability of rare events, separate CLIs (`apps.cli.prism_importance_main`, `apps.cli.dynamics_importance_main`,
`apps.cli.awsim_importance_main`) compare weighted samples from a fixed Q with ordinary P samples. Automatic updates of Q and
sequential stopping are not supported. Plans with `dynamics_schema_version: 2` also run a scalar OU model, whose true probability is
known in closed form, through the same CLI, with a manifest for resuming and a completion check. The entry point for every
target is `python3 -m apps.cli.importance_main`; the plan's `target:` selects the target. See
[docs/importance_sampling.md](docs/importance_sampling.md) for usage.

```bash
# ODE: compare a hand-written Q4 with ordinary P, 1000 samples each
python3 -m apps.cli.dynamics_importance_main \
  --sampling-plan configs/dynamics_importance_q4.yaml \
  --output-root artifacts/dynamics_importance_q4 \
  --max-samples 1000 --sampling-seed 20261011
```

## Applications

The same statistical evaluation is applied to three kinds of targets with different characteristics.

| Target | Judge | Example evaluation |
|---|---|---|
| Autoware + AWSIM (automated-driving AI) | AW-Checker (LTL) | Collision probability in scenarios such as U-turn (reproducing the experiment of [Tran et al., 2025] on this framework) |
| YOLO + KITTI + noise generation (image-recognition AI) | BBSL | Probability of missing a hazard under noise (rain, occlusion, blur), and overall risk with FT4D |
| PRISM (Markov chain) | Maude (LTL) | Estimating the failure probability of a DTMC and comparing it with the exact value from model checking |

## Outputs

| File | Contents |
|---|---|
| `--output` (JSONL) | One `EvaluationRecord` per sample (inputs, judgments, metrics, runtime metadata) |
| `--dataset-csv` | The same data as a table with one row per sample. Also used to resume statistical modes |
| `<output>.summary.json` | Final report of the statistical mode (estimate, interval, stop reason, seed) |
| `~/simulation_traces_sim_worker_*` (on each node) | AWSIM trace JSON, videos, `awsim.log`, `autoware.log` |

Only rows with `status` = `success` are used for statistics. Rows with `timeout`, `execution_error`, or `analysis_error` are recorded
but are not counted as samples.

## Tests

```bash
python3 -m pip install ".[test]"
python3 -m pytest
```

ROS, AWSIM, and a GPU are not needed. Tests that need AW-CheckerPy or AW-Runtime-Monitor are skipped when those tools are absent.

## Known limitations

- The user name and paths inside the containers (`/home/passd`) are fixed in the container profiles and the code.
- Calibrated ODE parameters exist only for Autoware 1.7.1.
- The main usage documents have an English version below the Japanese text. Design documents and experiment records are in Japanese
  only (marked "Japanese only" in the list below).

## Documentation

| Document | Contents |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Directory layout, data flow of distributed execution, error handling |
| [docs/cluster_operations.md](docs/cluster_operations.md) | Operating an AWSIM cluster (container profiles, automatic recovery, timeouts, monitoring, plotting) |
| [docs/autoware_versions.md](docs/autoware_versions.md) | Known issues with Autoware 1.8.0 / 1.9.0 (false MRM triggered by EKF diagnostics) |
| [docs/scenario_authoring.md](docs/scenario_authoring.md) | Adding and tuning AWSIM scenarios |
| [docs/extending.md](docs/extending.md) | Adding a target, a judge, or a statistical method (example: `bernoulli`) |
| [docs/validation/coverage.md](docs/validation/coverage.md) | Coverage validation of the statistical evaluation (on a target with known truth) |
| [docs/validation/gp_spurious_boundary_ou.md](docs/validation/gp_spurious_boundary_ou.md) | Record and analysis of the GP choosing places with no boundary (Japanese only) |
| [docs/targets/dynamics.md](docs/targets/dynamics.md) | The ODE/SDE target, comparison with AWSIM, calibration |
| [docs/targets/prism.md](docs/targets/prism.md) | The PRISM / Maude target |
| [docs/targets/bbsl_ft4d.md](docs/targets/bbsl_ft4d.md) | BBSL / FT4D integration |
| [docs/statistical_method_selection.md](docs/statistical_method_selection.md) | Choosing a statistical method |
| [docs/importance_sampling.md](docs/importance_sampling.md) | Using importance sampling (fixed P, fixed Q) |
| [docs/importance_sampling_design.md](docs/importance_sampling_design.md), [docs/awsim_importance_sampling_design.md](docs/awsim_importance_sampling_design.md) | Importance sampling design (Japanese only) |
| [docs/sde_importance_sampling_plan.md](docs/sde_importance_sampling_plan.md) | Implementation plan and progress of SDE importance sampling (Japanese only) |
| [docs/experiments/autoware_version_replay.md](docs/experiments/autoware_version_replay.md) | Record of the Autoware 1.7.1 / 1.8.0 / 1.9.0 comparison (Japanese only) |
| [docs/network_storm_control_guide.md](docs/network_storm_control_guide.md) | DDS and storm-control countermeasures |
| [docs/legacy.md](docs/legacy.md) | Commands of the legacy framework (not normally used, Japanese only) |
| [docs/refactor_design.md](docs/refactor_design.md), [docs/implementation_rules.md](docs/implementation_rules.md) | Design principles and implementation rules (Japanese only) |

## Citation

To cite this software, see [CITATION.cff](CITATION.cff) (also available from "Cite this repository" on GitHub).
If you use the FT4D evaluation, please also cite:

> Toshiaki Aoki, Daisuke Kawakami, Nobuo Chida, Takashi Tomita. Dataset Fault Tree Analysis for Systematic Evaluation of
> Machine Learning Systems. In *2020 IEEE 25th Pacific Rim International Symposium on Dependable Computing (PRDC)*,
> pp. 100–109, 2020. doi:[10.1109/PRDC50213.2020.00021](https://doi.org/10.1109/PRDC50213.2020.00021)

## References

- AW-Checker (LTL judgments on AWSIM traces): D. D. Tran, T. Tomita, T. Aoki. Safety Analysis of Autonomous Driving Systems:
  A Simulation-Based Runtime Verification Approach. *IEEE Transactions on Reliability*, 74(4):4574–4588, 2025.
  doi:[10.1109/TR.2025.3561455](https://doi.org/10.1109/TR.2025.3561455)
- BBSL (a formal specification language and specification-based testing for image recognition): K. Tanaka, T. Aoki, T. Tomita,
  D. Kawakami, N. Chida. Specification-Based Testing of the Image-Recognition Performance of Automated Driving Systems.
  *IEEE Access*, 13:6321–6349, 2025. doi:[10.1109/ACCESS.2024.3516082](https://doi.org/10.1109/ACCESS.2024.3516082)
  (First presented as: K. Tanaka et al. Specification Based Testing of Object Detection for Automated Driving Systems via BBSL.
  *ENASE 2023*, pp. 250–261.)
- DSMC: T. P. Gros et al. Deep Statistical Model Checking. *FORTE 2020*, LNCS 12136, pp. 96–114. doi:[10.1007/978-3-030-50086-3_6](https://doi.org/10.1007/978-3-030-50086-3_6)
- PyDSMC: T. P. Gros et al. PyDSMC: Statistical Model Checking for Neural Agents Using the Gymnasium Interface.
  *QEST+FORMATS 2025*, LNCS 16143, pp. 134–156. doi:[10.1007/978-3-032-05792-1_8](https://doi.org/10.1007/978-3-032-05792-1_8)
- MoGym: T. P. Gros et al. MoGym: Using Formal Models for Training and Verifying Decision-making Agents. *CAV 2022*,
  LNCS 13372, pp. 430–443. doi:[10.1007/978-3-031-13188-2_21](https://doi.org/10.1007/978-3-031-13188-2_21)
- COOL-MC: D. Gross et al. COOL-MC: A Comprehensive Tool for Reinforcement Learning and Model Checking. *SETTA 2022*,
  LNCS 13649, pp. 41–49. doi:[10.1007/978-3-031-21213-0_3](https://doi.org/10.1007/978-3-031-21213-0_3)

## Acknowledgments

This work was supported by JST CREST, "Creation of Formal Methods and Verification Tools for Next-Generation In-Vehicle Platform
Systems" (次世代車載基盤システムのための形式手法と検証ツールの創出).

## License

[Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for external tools.
