# 重点サンプリング (固定P・固定Q) の使い方

Using importance sampling with fixed P and fixed Q. **[English version below ↓](#english)**

稀な事象 (衝突・故障) の確率を少ない標本で推定するため、評価したい元の分布 **P** を固定したまま、
人間が設定した提案分布 **Q** で標本を生成し、各標本に P/Q の重みを記録します。
対象は PRISM、連続ダイナミクス (ODE/SDE)、AWSIM です。

- 現在の範囲は、**固定P・人手で指定した固定Q** での標本生成と、通常の P 標本との固定標本比較です。
  Q の自動更新や停止判定は扱いません。
- P/Q の定義、標本の追跡、比較の考え方は [importance_sampling_design.md](importance_sampling_design.md)、
  AWSIM の入力重点サンプリングは [awsim_importance_sampling_design.md](awsim_importance_sampling_design.md) を参照してください。

入口は `python3 -m apps.cli.importance_main` です。サンプリングプランの `target:` が対象を決め、対象専用のオプション（PRISM の `--stop-mode`、dynamics の `--phase` など）はその対象の plugin が加えます（`--sampling-plan` と一緒に `--help` を付けると一覧が出ます）。以下の例の `apps.cli.prism_importance_main` などの対象ごとの入口も、同じオプションのまま使えます。新しい対象を重点サンプリングに対応させる方法は [拡張の手順](extending.md) を参照してください。

## PRISM重点サンプリング（固定P・固定Q）

PRISM の `simple_reliability_dtmc` では、元のモデル遷移確率を **P** として固定したまま、人間が設定した提案遷移確率 **Q** で経路を生成できます。各経路に `log_p`、`log_q`、`log_importance_weight = log(P/Q)` を記録し、通常重要度推定でP上の故障確率を推定します。

標準運用は固定標本比較です。Qによる効率は、通常P標本との推定値、**同じ固定時点Hoeffding区間による区間幅**、ESS、最大重みを同じ標本数で比べて人間が判断します。Pのモデル確率を変更したり、Qを自動採用したりはしません。

```bash
# Q1で100件の重点標本と通常P標本を比較する
python3 -m apps.cli.prism_importance_main \
  --sampling-plan configs/prism_rare_event_q1.yaml \
  --output-root artifacts/prism_rare_event_q1_fixed_100 \
  --proposal-mode fixed_samples \
  --max-samples 100 \
  --sampling-seed 20261009
```

結果は `ordinary/records.jsonl`、`importance/records.jsonl`、`comparison.json` に保存されます。`comparison.json` の重点側は、PRISMでP/Qを厳密に計算できるため、自己正規化版ではなく通常重要度推定を既定として使います。

停止判定、候補Qの `suggest`、承認・自動更新、BBSLなどへのadapter追加は将来の拡張例です。AWSIMの固定P・固定Q入力重点サンプリングは設計済みですが、実装・実験の完了条件は [AWSIM入力重点サンプリング設計](awsim_importance_sampling_design.md) に分離しています。

## 微分方程式の入力重点サンプリング（固定P・固定Q）

U-turn ODEでは、ODEの式・キャリブレーション・ノイズ設定を変更せず、`dx0`、`ego_speed`、`npc_speed` の**入力分布**をP/Qとして扱います。Pは評価したい元の一様入力分布、Qは人間が設定する標本生成用の分布です。QはPの全範囲を残す混合分布に限定しているため、入力ごとの `log_p`、`log_q`、`log_importance_weight = log(P/Q)` を正確に記録できます。

実装済みの範囲は、固定P・人手指定の固定Q・指定件数の標本生成・P/Q重み付き比較です。SDEでは、Euler--MaruyamaのBrownian増分について、人間指定のP/Q Gaussian drift schedule（直接Qまたはdefensive Gaussian Q）を評価し、入力とノイズ経路を合わせたP/Q重みを記録します。拡散係数の変更やQの自動更新は扱いません。数式と設定は[重点サンプリング設計のSDE節](importance_sampling_design.md#sdeノイズ経路の重点サンプリング)を参照してください。

### 1. まず Q=P で計算経路を確認する

`configs/dynamics_importance_baseline.yaml` はQをPと同一にした検証用設定です。同じseedでは通常標本と重点標本の入力列が一致し、各標本の対数重みは0、ESSは標本数になります。

```bash
python3 -m apps.cli.dynamics_importance_main \
  --sampling-plan configs/dynamics_importance_baseline.yaml \
  --output-root artifacts/dynamics_q_equals_p \
  --max-samples 100 \
  --sampling-seed 42
```

### 2. 人間が設定した Q を固定標本で比較する

例えば `configs/dynamics_importance_q4.yaml` は、衝突が起きやすいと考えた入力領域へ `dx0`、ego速度、NPC速度を偏らせるQです。Pは変更されません。

```bash
python3 -m apps.cli.dynamics_importance_main \
  --sampling-plan configs/dynamics_importance_q4.yaml \
  --output-root artifacts/dynamics_importance_q4 \
  --max-samples 1000 \
  --sampling-seed 20261011
```

結果は次に保存されます。

- `ordinary/records.jsonl`: Pで生成した通常標本
- `importance/records.jsonl`: Qで生成した重み付き標本
- `comparison.json`: 推定値、ESS、最大重み、区間幅、標本数

比較器は `target`、`case_kind`、`target_measure_id` の一致を検査するため、異なる対象やPを誤って比較しません。`comparison.json` には二つの目的の区間を分けて保存します。

- `diagnostic`: Q候補の効率比較用。重点推定の正規近似区間幅、ESS、複数seedでの推定値のばらつきを見る。事象を1件も観測しない場合と、全ての標本の寄与が等しく標本の分散が0の場合（例：二値の対象で全標本が事象）は、区間を出さず `information: insufficient` とする（後者は 2026-11-17 から。下の「8.」）。
- `guarantee`: 重み上限を用いた固定時点のHoeffding区間と経験的Bernstein区間。採用後の固定Qについて、区間が真値を含むかを確認するためだけに使う。`comparable` は互換のために残した `guarantee.hoeffding` と同じ内容。

重み上限が大きいQは保証用の区間では不利に見え、稀な事象では現実的なNで区間幅が対象確率より桁違いに広くなるため、**Q候補の順位付けに `guarantee` / `comparable` の区間幅は使いません**。

### 3. 複数の人手候補を同じ条件で比べる

候補Qごとに同じ外側seed集合・同じ標本数で実行します。外側seedから各標本のseedを重複しない範囲へ写像するため、別seed実験の標本は重なりません。

```bash
for candidate in q2 q3 q4; do
  for seed in $(seq 1 20); do
    python3 -m apps.cli.dynamics_importance_main \
      --sampling-plan "configs/dynamics_importance_${candidate}.yaml" \
      --output-root "artifacts/dynamics_candidate_ranking/${candidate}/seed_${seed}" \
      --max-samples 100 \
      --sampling-seed "${seed}"
  done
done
```

実行例では、Q2・Q3・Q4を20 seed × 各100標本で比較しました。診断用区間幅の平均はQ4が `0.02125`、Q3が `0.02476`、Q2が `0.02677` でした。一方で平均ESSはQ4が約`82.5`、Q3が約`83.7`、Q2が約`87.2` です。この結果はQ4を**次に人間が検討する候補**とする根拠であり、自動承認・自動適用を意味しません。

### 4. U ターン以外の SDE モデル（スカラー OU）

`dynamics_schema_version: 2` のプランでは、登録されたモデル（現在は `ou_scalar`）を同じ CLI で実行できます。target 側にモデル・初期値・刻み幅・事象を書き、Q はノイズ経路だけを変えます。真の確率が式で分かるので、推定と区間の検証に使えます。

```bash
python3 -m apps.cli.dynamics_importance_main \
  --sampling-plan configs/dynamics_importance_ou_gaussian_q1.yaml \
  --output-root artifacts/ou_q1 \
  --max-samples 1000 \
  --phase final
```

v2 プランは `manifest.json` に P・Q・乱数の root・予定の N を記録し、同じコマンドで中断した標本から再開します（設定が違えば停止します）。失敗した標本は `--retry-failed` で同じ乱数のまま再試行し、未解決の標本が残る場合 `comparison.json` は `final_status: incomplete` になります。設計と検証結果は [SDE 重点サンプリング実装計画](sde_importance_sampling_plan.md) を参照してください。

### 5. 提案分布の種類と混合

v2 プランでは、Q を `proposal.definition.noise` に書けます。平均・共分散などは innovation（標準化した Brownian 増分）の単位です。既存の `noise_path_q`（SDE ドリフトの単位）も引き続き使えます。

| `kind` | 内容 |
|---|---|
| `gaussian` | 平均の規則と、チャネル名つきの共分散（モード別も可）。正定値でない行列は拒否し、勝手に補正しない |
| `student_t` | 自由度 `dof`（既定 5）、位置の規則、尺度行列 `scale`。`covariance` を書くと、その共分散になるよう尺度を決める |
| `laplace` | チャネルごとに独立な Laplace |
| `mixture` | 経路ごとに成分を 1 回選ぶ混合。`{kind: target}` で P 自身を成分にでき、`defensive_weight`（β）を書くと重みは 1/β 以下になり、保証用の区間が使える |

平均の規則は `constant`、`piecewise`（時刻・モードの区分。区分ごとに別の規則も置ける）、`state_threshold`、`affine_state` です。書き方の例は [重点サンプリング設計](importance_sampling_design.md#提案分布innovation-の法則) を参照してください。

### 6. Q の調整と固定

候補の Q を pilot で比べて記録し、選んだものを最終プランとして固定します。pilot は最終実行と別の乱数系列を使います。

```bash
python3 -m tools.validation.is_tuning run \
  --base-plan configs/is_tuning/ou_a_3sd_upper/base.yaml \
  --candidates configs/is_tuning/ou_a_3sd_upper/q1.yaml \
  --output-dir artifacts/is_tuning/ou_a_3sd_upper/q1 --samples 1000 --root-entropy 1
python3 -m tools.validation.is_tuning fix \
  --output-dir artifacts/is_tuning/ou_a_3sd_upper/q1 --trial q1_s1.0 \
  --plan-out configs/my_final_q1.yaml
```

`configs/is_tuning/` にモデル A・B の候補と pilot の記録、`configs/is_final/` に固定した最終プランがあります。

### 7. そのほかのモデルと保存の方式

- 登録モデルは `ou_scalar`（スカラー OU）、`ou_augmented`（状態を拡大した OU、ノイズは 1 本）、`nonlinear2d`（非線形のドリフトと状態依存の拡散）、`uturn` です。U ターンも v2 プランなら同じ Q を使えます（Q = P なら従来の判定と一致します）。
- `--artifacts summary` は、軌道をファイルに書かずにメモリ内で判定し、判定した記録だけを保存します。
- 真の値が分からないモデルは、`tools.validation.compare_to_reference` で、独立な参照推定と比べます。

### 8. 正解が分かる対象での検証で見つけて直した問題（2026-11-17）

正解が式で分かる対象（有限二状態 `targets/two_state`、既知の領域 `targets/known_region`）で、共通の統計評価を独立計算・正確計算と比べました
（`tools/validation/ch6_pending/`、結果は [validation/coverage.md](validation/coverage.md) の「正解が分かる対象での追加検証」、
個票は [results/validation/](../results/validation/)）。その照合で、共通の重点サンプリングの評価に次の 2 つの問題が見つかり、直しました。

1. **自己正規化 IS の推定値が丸めで 1 を超え、区間が失われていた。**
   - 起きていたこと：正規化した重みを 1 つずつ丸めてから足していたため、全標本が事象（k = N）のとき、推定値が 1.0000000000000007 になっていた。
     その結果、正規近似の区間が [0, 1] の外に出て、区間なしになっていた。
   - 直した内容：推定値を「重み × 値の和 ÷ 重みの和」の 1 回の割り算で計算する形に変えた。この形では分子が分母を超えないので、
     推定値は常に [0, 1] に入る（全標本が事象なら正確に 1）。
   - 確認：無作為な重みの試験で、直す前の形は 3,733 回 [0, 1] の外に出て、直した後は 0 回だった。
   - 影響：通常 IS（PRISM・SDE・AWSIM の既定）は無関係。
2. **全ての寄与が等しいとき、幅 0 の正規近似区間を出していた。**
   - 起きていたこと：通常 IS は、全ての寄与が等しいと標本の分散が 0 になり、幅 0 の区間を出していた。
     そのため `--stop-mode importance_width`（正規近似の区間幅で止める方式）は、二値の対象で最初の 2 標本がどちらも事象だと、n = 2 で止まっていた。
     p = 0.01、q = 0.1 の検証では、2,000 回中 13 回がこれに当たり、いずれも真値を含んでいなかった。
     自己正規化 IS も、全標本が事象のときに幅 0 の区間 (1, 1) を出していた。
   - 直した内容：分散 0 は、事象がない場合と同じく誤差について情報がない状態である。そこで、通常 IS と自己正規化 IS の両方で、
     点推定だけを出し、区間は出さない（`information: insufficient`）ことにした。幅で止める方式は、区間がないので標本を集め続ける。
     停止の規則そのものは変えていない。逐次の幅の規則は、分散の過小評価で止まってはならない。Glynn と Whitt（1992）が幅に正の項を
     足すのもこのためである。
   - 確認：同じ種で実行し直すと、変わったのはこの 13 回だけで、すべて 108〜180 標本まで進んで真値を含んだ。
   - 影響：重みが連続な対象（AWSIM・SDE）では、寄与が全て等しくなるのは事象がない場合だけで、その場合はもともと区間を出していなかった。

**`importance_width` の使い方の注意。** 直した後も、この方式の停止時の被覆率は 74.4% で、名目の 95% を下回ります（p = 0.01、q = 0.1、全幅 0.01）。
推定値が真値より小さい回は分散も小さく見積もられ、早く止まるためです。標本の分散で幅を決めて逐次に止める方式は漸近的にしか保証されず、
有限標本では被覆率が下がることが知られています（Chow and Robbins 1965、Glynn and Whitt 1992、Singham and Schruben 2012。
書誌は coverage.md の参考文献）。保証が必要な場合は `--stop-mode weighted_sequential`（重み上限を使う逐次判定）を使います。

---

<a id="english"></a>

# English: Using importance sampling (fixed P, fixed Q)

To estimate the probability of rare events (collisions, failures) with fewer samples, samples are generated from a human-specified
proposal distribution **Q** while the original distribution **P** to be evaluated stays fixed, and each sample records its P/Q weight.
The targets are PRISM, continuous dynamics (ODE/SDE), and AWSIM.

- The current scope is sample generation with **fixed P and a hand-specified fixed Q**, and fixed-sample comparison with ordinary
  P samples. Automatic updates of Q and stopping rules are not supported.
- See [importance_sampling_design.md](importance_sampling_design.md) for the definition of P/Q, sample tracking, and how comparisons
  work, and [awsim_importance_sampling_design.md](awsim_importance_sampling_design.md) for input importance sampling on AWSIM
  (both Japanese only).

The entry point is `python3 -m apps.cli.importance_main`. The plan's `target:` selects the target, and the target's plugin adds its
own options (PRISM `--stop-mode`, dynamics `--phase`, ...; add `--help` together with `--sampling-plan` to list them). The per-target
entry points in the examples below, such as `apps.cli.prism_importance_main`, keep working with the same options. See
[Extending the framework](extending.md) to add importance sampling to a new target.

## PRISM importance sampling (fixed P, fixed Q)

For PRISM's `simple_reliability_dtmc`, paths can be generated with human-specified proposal transition probabilities **Q** while the
original model transition probabilities **P** stay fixed. Each path records `log_p`, `log_q`, and
`log_importance_weight = log(P/Q)`, and the failure probability under P is estimated with the ordinary importance sampling estimator.

The standard workflow is a fixed-sample comparison. A human judges the efficiency of Q by comparing, at the same sample size, the
estimate, **the width of the same fixed-time Hoeffding interval**, the ESS, and the maximum weight against ordinary P samples. The model
probabilities of P are never changed, and Q is never adopted automatically.

```bash
# Compare 100 importance samples from Q1 with ordinary P samples
python3 -m apps.cli.prism_importance_main \
  --sampling-plan configs/prism_rare_event_q1.yaml \
  --output-root artifacts/prism_rare_event_q1_fixed_100 \
  --proposal-mode fixed_samples \
  --max-samples 100 \
  --sampling-seed 20261009
```

Results are saved in `ordinary/records.jsonl`, `importance/records.jsonl`, and `comparison.json`. Because PRISM can compute P/Q
exactly, the importance side of `comparison.json` uses the ordinary importance sampling estimator by default, not the self-normalized
one.

Stopping rules, `suggest` for candidate Q, approval and automatic updates, and adapters for BBSL and other targets are possible future
extensions. Fixed-P / fixed-Q input importance sampling for AWSIM has been designed; its implementation and experiment completion
criteria are described separately in the [AWSIM input importance sampling design](awsim_importance_sampling_design.md)
(Japanese only).

## Input importance sampling for differential equations (fixed P, fixed Q)

For the U-turn ODE, the **input distribution** of `dx0`, `ego_speed`, and `npc_speed` is treated as P/Q, without changing the ODE
equations, calibration, or noise settings. P is the original uniform input distribution to be evaluated, and Q is a human-specified
distribution for generating samples. Q is restricted to mixtures that keep the whole support of P, so `log_p`, `log_q`, and
`log_importance_weight = log(P/Q)` can be recorded exactly for each input.

The implemented scope is fixed P, a hand-specified fixed Q, generating a given number of samples, and comparison with P/Q weights.
For the SDE, a human-specified P/Q Gaussian drift schedule (direct Q or defensive Gaussian Q) is evaluated on the Brownian increments
of Euler–Maruyama, and the P/Q weight of the inputs and the noise path together is recorded. Changing the diffusion coefficients and
updating Q automatically are not supported. See the SDE section of the [importance sampling design](importance_sampling_design.md)
(Japanese only) for the formulas and settings.

### 1. First check the computation path with Q = P

`configs/dynamics_importance_baseline.yaml` is a check configuration in which Q is identical to P. With the same seed, the input
sequences of the ordinary and importance samples match, the log weight of every sample is 0, and the ESS equals the sample size.

```bash
python3 -m apps.cli.dynamics_importance_main \
  --sampling-plan configs/dynamics_importance_baseline.yaml \
  --output-root artifacts/dynamics_q_equals_p \
  --max-samples 100 \
  --sampling-seed 42
```

### 2. Compare a human-specified Q on fixed samples

For example, `configs/dynamics_importance_q4.yaml` is a Q that biases `dx0`, the ego speed, and the NPC speed toward the input region
considered likely to collide. P is not changed.

```bash
python3 -m apps.cli.dynamics_importance_main \
  --sampling-plan configs/dynamics_importance_q4.yaml \
  --output-root artifacts/dynamics_importance_q4 \
  --max-samples 1000 \
  --sampling-seed 20261011
```

Results are saved as follows.

- `ordinary/records.jsonl`: ordinary samples generated from P
- `importance/records.jsonl`: weighted samples generated from Q
- `comparison.json`: estimates, ESS, maximum weight, interval widths, sample sizes

The comparator checks that `target`, `case_kind`, and `target_measure_id` match, so different targets or different P are never
compared by mistake. `comparison.json` stores intervals for two purposes separately.

- `diagnostic`: for comparing the efficiency of candidate Qs. Look at the normal-approximation interval width of the importance
  estimate, the ESS, and the spread of estimates over several seeds. If no event is observed, or every sample contributes the same
  value (zero sample variance, e.g. every sample of a two-valued target is an event), no interval is reported and `information` is
  `insufficient` (the latter since 2026-11-17; see 8. below).
- `guarantee`: fixed-time Hoeffding and empirical Bernstein intervals using the weight bound. Used for a fixed Q once it is adopted,
  only to check that the interval contains the true value. `comparable` is kept for compatibility and equals `guarantee.hoeffding`.

A Q with a large weight bound looks worse on these intervals, and for rare events they are orders of magnitude wider than the target
probability at a realistic N, so **the width of the `guarantee` / `comparable` intervals is not used to rank candidate Qs**.

### 3. Compare several hand-written candidates under the same conditions

Run each candidate Q with the same set of outer seeds and the same sample size. The outer seed is mapped to non-overlapping ranges of
per-sample seeds, so samples from experiments with different seeds never overlap.

```bash
for candidate in q2 q3 q4; do
  for seed in $(seq 1 20); do
    python3 -m apps.cli.dynamics_importance_main \
      --sampling-plan "configs/dynamics_importance_${candidate}.yaml" \
      --output-root "artifacts/dynamics_candidate_ranking/${candidate}/seed_${seed}" \
      --max-samples 100 \
      --sampling-seed "${seed}"
  done
done
```

In this example, Q2, Q3, and Q4 were compared with 20 seeds × 100 samples each. The mean diagnostic interval width was `0.02125` for
Q4, `0.02476` for Q3, and `0.02677` for Q2. The mean ESS, on the other hand, was about `82.5` for Q4, `83.7` for Q3, and `87.2` for Q2.
This result supports Q4 as **the next candidate for a human to consider**; it does not mean automatic approval or adoption.

### 4. SDE models other than the U-turn (scalar OU)

A plan with `dynamics_schema_version: 2` runs a registered model (currently `ou_scalar`) through the same CLI. The target side names
the model, the initial value, the step size and the event; Q changes only the Brownian path. The true probability is known in closed
form, so the model is useful for checking estimates and intervals.

```bash
python3 -m apps.cli.dynamics_importance_main \
  --sampling-plan configs/dynamics_importance_ou_gaussian_q1.yaml \
  --output-root artifacts/ou_q1 \
  --max-samples 1000 \
  --phase final
```

A v2 plan records P, Q, the random-number root and the planned N in `manifest.json`, and the same command resumes from the samples
that are missing (it stops if the settings differ). `--retry-failed` retries failed samples with the same random numbers; while any
sample is unresolved, `comparison.json` has `final_status: incomplete`. The design and the validation results are in the
[SDE importance-sampling implementation plan](sde_importance_sampling_plan.md) (Japanese only).

### 5. Proposal families and mixtures

In a v2 plan, Q can be written as `proposal.definition.noise`. Means and covariances are in innovation units (the standardised
Brownian increment). The existing `noise_path_q` (SDE drift units) keeps working.

| `kind` | Contents |
|---|---|
| `gaussian` | a mean rule and a covariance over named channels (optionally per mode). A matrix that is not positive definite is rejected, never adjusted |
| `student_t` | degrees of freedom `dof` (default 5), a location rule, and a scale matrix `scale`. With `covariance`, the scale is set so that the law has that covariance |
| `laplace` | independent Laplace per channel |
| `mixture` | a component chosen once per path. `{kind: target}` makes P itself a component; with `defensive_weight` (beta) the weight is at most 1/beta and the guarantee intervals are available |

Mean rules are `constant`, `piecewise` (time/mode windows; a window may hold another rule), `state_threshold` and `affine_state`.
See the [importance sampling design](importance_sampling_design.md) (Japanese only) for examples.

### 6. Tuning and fixing Q

Compare candidate Qs in pilot runs, record them, and fix the chosen one as the final plan. Pilot runs use random streams separate
from the final runs.

```bash
python3 -m tools.validation.is_tuning run \
  --base-plan configs/is_tuning/ou_a_3sd_upper/base.yaml \
  --candidates configs/is_tuning/ou_a_3sd_upper/q1.yaml \
  --output-dir artifacts/is_tuning/ou_a_3sd_upper/q1 --samples 1000 --root-entropy 1
python3 -m tools.validation.is_tuning fix \
  --output-dir artifacts/is_tuning/ou_a_3sd_upper/q1 --trial q1_s1.0 \
  --plan-out configs/my_final_q1.yaml
```

`configs/is_tuning/` holds the candidates and pilot records for models A and B, and `configs/is_final/` the fixed final plans.

### 7. Other models and storage

- The registered models are `ou_scalar` (scalar OU), `ou_augmented` (augmented-state OU with one noise channel), `nonlinear2d`
  (nonlinear drift and state-dependent diffusion) and `uturn`. With a v2 plan the U-turn takes the same proposals (with Q = P it
  reproduces the existing result).
- `--artifacts summary` judges trajectories in memory without writing them and stores only the judged records.
- Models without a known truth are compared with an independent reference by `tools.validation.compare_to_reference`.

### 8. Problems found and fixed by checks on known-truth targets (2026-11-17)

The shared statistical evaluation was compared with independent and exact calculations on targets whose truth has a formula
(the finite two-state target `targets/two_state` and the known region `targets/known_region`; `tools/validation/ch6_pending/`).
The results are in "Further validation on targets with a known truth" of [validation/coverage.md](validation/coverage.md), and the
per-run files are in [results/validation/](../results/validation/). The comparison found two problems in the shared
importance-sampling evaluation; both are fixed.

1. **Rounding pushed the self-normalized IS estimate above 1 and lost the interval.**
   - What happened: the normalized weights were rounded one by one before being summed. When every sample was an event (k = N),
     the estimate became 1.0000000000000007. The normal-approximation interval then fell outside [0, 1], and no interval was reported.
   - The fix: the estimate is now one division, (sum of weight × value) / (sum of weights). The numerator can no longer exceed the
     denominator, so the estimate always stays in [0, 1] (exactly 1 when every sample is an event).
   - Check: in a test with random weights, the old form left [0, 1] 3,733 times and the new form 0 times.
   - Impact: ordinary IS (the default for PRISM, SDE and AWSIM) is not affected.
2. **Equal contributions gave a zero-width normal-approximation interval.**
   - What happened: when all contributions were equal, ordinary IS had a sample variance of 0 and reported a zero-width interval.
     `--stop-mode importance_width` (stopping on the normal-approximation width) therefore stopped at n = 2 when the first two
     samples of a two-valued target were both events. In the check with p = 0.01 and q = 0.1, 13 of 2,000 runs did so, and none of
     them contained the truth. Self-normalized IS likewise reported the zero-width interval (1, 1) when every sample was an event.
   - The fix: zero variance carries no information about the error, like no observed event. Both ordinary and self-normalized IS now
     report the point estimate without an interval (`information: insufficient`), so a width stop keeps sampling. The stopping rule
     itself is unchanged. A sequential width rule must not stop on an underestimated variance; Glynn and Whitt (1992) add a positive
     term to the width for this reason.
   - Check: rerun with the same seeds, only those 13 runs changed; they continued to 108–180 samples and all contained the truth.
   - Impact: with continuous weights (AWSIM, SDE), all contributions are equal only when there is no event, and that case already
     gave no interval.

**A caveat for `importance_width`.** Even after the fix, its coverage at stop is 74.4%, below the nominal 95% (p = 0.01, q = 0.1,
full width 0.01). Runs whose estimate is below the truth also have a smaller estimated variance and stop early. A sequential rule
that sets the width from the sample variance has only an asymptotic guarantee, and its finite-sample coverage is known to fall
(Chow and Robbins 1965; Glynn and Whitt 1992; Singham and Schruben 2012; references in coverage.md). When a guarantee is needed,
use `--stop-mode weighted_sequential` (the sequential decision with a weight bound).
