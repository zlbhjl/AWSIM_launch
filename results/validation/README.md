# 統計評価の検証データ（個票）

Per-repetition files of the known-truth validation in docs/validation/coverage.md. **[English version below ↓](#english)**

[docs/validation/coverage.md](../../docs/validation/coverage.md) の表と結論の元になった、1 回ごとの結果です。
正解が式で分かる対象で、共通の統計評価を何千回もくり返した記録で、AWSIM の実験の結果は含みません。
ファイルは実行の出力 (`artifacts/<同じ名前>/`) をそのまま写したものです。CSV は加工していません。

## フォルダ

| フォルダ | 内容 | coverage.md の節 | コード |
|---|---|---|---|
| `coverage_20261018_iid_v2/` | legacy の統計モード（二項区間、逐次確率比検定、EBStop）。各条件 2,000 回 | legacy の統計モード | `d9028e8` 以降 |
| `coverage_20261018_rules/` | `--stopping-rule` の停止規則。各条件 2,000 回 | `--stopping-rule` の新しい統計アルゴリズム | `d9028e8` 以降 |
| `coverage_20261117_dkw_remeasure/` | DKW の 7 条件（2026-10-19 に修正後に測った行の測り直し。同じ条件・同じ種で、表の値をすべて再現） | legacy の統計モード、探索データを再利用した場合 | `b7d3282` |
| `coverage_20261117_dkw_simultaneous/` | DKW の複数指標の同時評価（`--dkw-simultaneous`）。6 条件。区間の独立な再計算を含む | DKW の複数指標の同時評価 | `b7d3282` |
| `coverage_final_n1000/` | SDE の重点サンプリング（モデル A・B）、N = 1,000、35 条件 | SDE の重点サンプリング | `794a628` 以降 |
| `coverage_final_n10000/` | 同じ 35 条件を N = 10,000 で。条件ごとのフォルダと実行スクリプト `run_all.sh` | 同上（N = 10,000） | `34370ff` |
| `ch6_pending_20261117/` | 正解が分かる対象での追加検証（FT4D、自己正規化 IS、重み付き逐次判定、DKW の帯全体と別の分位点、GP 探索）。`independent_checks.json` は独立計算、`p1_tables.json` は上の個票の再集計 | 正解が分かる対象での追加検証 | `a9e9e10` |
| `ch6_is4w_zero_variance_fix_20261117/` | 正規近似の幅で止める IS（IS-4-WIDTH）を、幅 0 の区間の修正後に同じ種で実行し直したもの | 同上の「分かったこと」5 | `34bc789` |
| `ch6_snis_fix_20261117/` | 自己正規化 IS の丸めの修正の前後で、有限和の照合を比べた記録 | 同上の「分かったこと」1 | `a9e9e10` |
| `gp_batch_comparison_20261204/` | GP 探索で、各組の結果がすべてそろってから次の組を選ぶ方式（`--gp-batch-update`）と現行方式の比較。円と半平面、到着時刻の 3 条件、各 100 回 | — （フォルダの README） | `b4378ff` |

各フォルダの `summary.json` は条件ごとの集計、`runs.csv`（または `runs_<項目>.csv`）は 1 回ごとの結果です。
`manifest.json` または `code_commit.txt` に、使ったコードのコミットがあります。

## 公開していないもの

- **修正前のコードで取った実行。** 2026-10-18 の DKW の行（coverage.md の表の ( ) の値）と、幅 0 の区間の修正前の IS-4-WIDTH の個票です。
  そのため `coverage_20261018_iid_v2/` からは、修正前の DKW の条件 `dkw_iid_eps0.15` を除いています（`runs.csv`、`summary.json`、`stdout.txt`）。
  `ch6_pending_20261117/summary.json` には修正前の IS-4-WIDTH の集計が残っていますが、個票は修正後の
  `ch6_is4w_zero_variance_fix_20261117/` だけを置いています。
- **`runs.jsonl`。** 同じフォルダの CSV と同じ内容なので除きました。
- **SDE のモデル D（U ターン）。** 研究結果の公開を保留しているため、含めていません。

## 再現

各実行は、同じコミットと同じ種で、同じ結果になります。コマンドは coverage.md の各節の「再現」にあります。

---

<a id="english"></a>

# English: Validation data of the statistical evaluation (per-repetition files)

These are the per-repetition results behind the tables and findings in [docs/validation/coverage.md](../../docs/validation/coverage.md).
They record the shared statistical evaluation repeated thousands of times on targets whose truth has a formula; they contain no AWSIM experiment results.
The files are unmodified copies of the run outputs (`artifacts/<same name>/`); the CSV files are as written.

## Folders

| Folder | Contents | Section of coverage.md | Code |
|---|---|---|---|
| `coverage_20261018_iid_v2/` | Legacy statistical modes (binomial intervals, sequential probability ratio test, EBStop), 2,000 runs per condition | Legacy statistical modes | from `d9028e8` |
| `coverage_20261018_rules/` | Stopping rules of `--stopping-rule`, 2,000 runs per condition | New statistical algorithms | from `d9028e8` |
| `coverage_20261117_dkw_remeasure/` | Seven DKW conditions (the rows measured after the fix on 2026-10-19, run again with the same settings and seeds; every table value reproduced) | Legacy statistical modes; reusing exploration data | `b7d3282` |
| `coverage_20261117_dkw_simultaneous/` | Several DKW metrics at once (`--dkw-simultaneous`), 6 conditions, with an independent recomputation of the intervals | Several DKW metrics at once | `b7d3282` |
| `coverage_final_n1000/` | SDE importance sampling (models A and B), N = 1,000, 35 conditions | SDE importance sampling | from `794a628` |
| `coverage_final_n10000/` | The same 35 conditions at N = 10,000; one folder per condition and the run script `run_all.sh` | Same (N = 10,000) | `34370ff` |
| `ch6_pending_20261117/` | Further validation on known-truth targets (FT4D, self-normalized IS, weighted sequential decision, whole DKW band and other quantiles, GP exploration). `independent_checks.json` holds the independent calculations; `p1_tables.json` re-aggregates the files above | Further validation on targets with a known truth | `a9e9e10` |
| `ch6_is4w_zero_variance_fix_20261117/` | IS stopped by normal-approximation width (IS-4-WIDTH), run again with the same seeds after the zero-width interval fix | Same section, Finding 5 | `34bc789` |
| `ch6_snis_fix_20261117/` | The finite-sum check of self-normalized IS before and after the rounding fix | Same section, Finding 1 | `a9e9e10` |
| `gp_batch_comparison_20261204/` | GP exploration that chooses the next batch only after every result of the current one is in (`--gp-batch-update`), compared with the current method. Circle and half-plane, three arrival-time conditions, 100 runs each | — (README in the folder) | `b4378ff` |

In each folder, `summary.json` aggregates each condition and `runs.csv` (or `runs_<item>.csv`) has one row per run.
`manifest.json` or `code_commit.txt` records the commit of the code used.

## Not published

- **Runs taken with code before a fix**: the DKW rows of 2026-10-18 (the values in ( ) in the coverage.md tables) and the IS-4-WIDTH runs before the zero-width interval fix.
  The pre-fix DKW condition `dkw_iid_eps0.15` is therefore removed from `coverage_20261018_iid_v2/` (`runs.csv`, `summary.json`, `stdout.txt`).
  `ch6_pending_20261117/summary.json` still contains the pre-fix IS-4-WIDTH aggregate, but the only per-run IS-4-WIDTH file is the fixed one in
  `ch6_is4w_zero_variance_fix_20261117/`.
- **`runs.jsonl`**: removed because it has the same content as the CSV files in the same folder.
- **SDE model D (U-turn)**: not included, because its research results are held back.

## Reproducing

Each run gives the same results with the same commit and seeds. The commands are under "Reproducing" in each section of coverage.md.
