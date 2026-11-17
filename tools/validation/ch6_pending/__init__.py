"""Thesis chapter 6 validations that were still pending on 2026-11-17, run as one suite.

Conditions follow the thesis plan (jaist-master-thesis, docs/outline/
第6章_真値検証のパラメータと評価指標_20261116.txt and 第6章_未実施検証の実行条件_20261117.txt).
Each item has an independent calculation (written separately from the code under
test) and, where the plan asks for it, repeated experiments through the shared code.

    python3 -m tools.validation.ch6_pending.run --pilot 3     # cost estimate
    python3 -m tools.validation.ch6_pending.run               # everything
"""
