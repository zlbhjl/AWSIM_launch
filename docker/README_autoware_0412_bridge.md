# 旧環境の Autoware（autoware0412）を bridge で動かす image

作成: 2026-11-06

## 目的

論文用の実験 E3c（[ホストとコンテナの比較](../docs/awsim_paper_experiment_plan.md)）で、ホストに入っている旧環境の Autoware を、
コンテナでも同じ版で動かすための image と profile です。

旧環境の image `autoware_internal:2026` は、これまで `legacy` profile（`network_mode=host`、`privileged=true`）で動かしていました。
この設定では ROS 2 / Cyclone DDS の通信が学内 LAN に出て、storm-control の原因になりました（ネットワーク管理者から連絡を受けた）。
そのため、旧環境の image を `legacy` profile で動かしてはいけません。

## 中身

| もの | 内容 |
|---|---|
| image `autoware_internal:2026-0412-bridge` | `autoware_internal:2026` に、Xvfb を足し、DDS の設定を loopback だけのものに置き換えただけ。Autoware・AWSIM・scenario のコードは変えていない |
| profile `autoware0412_bridge` | network・security・mount・起動の手順は `autoware171` と同じ（bridge、非 privileged、loopback だけの `cyclonedds.xml` を mount、Python の依存は `awsim_python_deps/py310` を mount） |

### ホストと同じ Autoware であることの確認（2026-11-06、21号機）

| 確認 | ホスト `~/autoware` | image 内 `/home/passd/autoware` |
|---|---|---|
| repository | `dtanony/autoware0412` | 同じ |
| commit | `6784dc9 Update README` | 同じ |
| `autoware.universe` の版 | 0.41.2（`autoware.repos`） | 同じ |
| `libautoware_ekf_localizer.so` の md5 | `24f7b83112e9bf63de27dede21ccc833` | 同じ |

AWSIM（`awsim_labs`）、`AWSIMScriptPy`、`AW-Runtime-Monitor`、`aw-cheaker`、`autoware_map` は、profile でホストのものを mount します。
そのため、ホストで動かす場合とコンテナで動かす場合で、Autoware 以外のソフトウェアも同じになります。

### 元の image の状態（確認済み）

- `ray` が入っていない → profile で `awsim_python_deps/py310` を mount すると、`ray 2.55.0`、`scikit-learn 1.7.2`、`numpy 1.24.4`、`scipy 1.8.0`、`grpc` が import できる
- Xvfb が入っていない（`legacy` は起動のたびに apt で入れていた）→ image に入れた
- `~/.bashrc` で `CYCLONEDDS_URI=file:///home/passd/cyclonedds.xml` を設定している → image 内のこのファイルを loopback だけのもの（`docker/cyclonedds_awsim.xml`、ホストの `~/cyclonedds.xml` と同じ内容）に置き換え、さらに profile でも mount する

## 作り方

```bash
cd /home/passd/AWSIM_launch
docker build -f docker/autoware_0412_bridge.Dockerfile -t autoware_internal:2026-0412-bridge docker
```

E3c は 21号機だけで行うので、他の号機には配布しません。

## 使い方

scenario の設定は、ホストで動かす場合と同じものを明示します（`--scenario-profile` を省略すると既定の設定になります）。

```bash
python3 run_orchestrator_cluster_v2.py ... \
  --container-profile autoware0412_bridge \
  --scenario-profile legacy \
  --headless
```

## 注意

- `legacy` profile は互換のために残っていますが、旧環境の image で実験するときは必ず `autoware0412_bridge` を使ってください。
- ホストで旧環境の Autoware を動かす場合も、`~/.bashrc` の `CYCLONEDDS_URI` がホストの loopback だけの `~/cyclonedds.xml`
  （SHA-256 `026239b4…`）を指していることを確認してください。
