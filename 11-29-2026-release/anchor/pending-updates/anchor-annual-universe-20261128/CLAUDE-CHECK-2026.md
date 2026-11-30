# 给 Claude 的2026年度名单复现结果

2026-11-28使用正式venv成功运行build_roster.py --year 2026 --check。5231条参考记录，5230条符合基础市场条件，2746条通过量价筛选，前100名单与实盘完全相同。

{
  "year": "2026",
  "cutoff": "2025-12-31",
  "reference_rows": 5231,
  "eligible": 5230,
  "qualified": 2746,
  "rejected_counts": {
    "ADV_BELOW2M": 613,
    "MISSING_SHARE_CLASS_FIGI": 1013,
    "INVALID_PRIOR_BAR": 60,
    "PRICE_BELOW3": 783,
    "INSUFFICIENT_PRIOR_BARS": 15
  },
  "sha256": "cf2f61b6416872e4ab46d0522486ad931be01460d54c51164b711cd9867b1a72",
  "evidence": "<EXTERNAL_DRIVE>/Averra Archives/Quant Research/anchor-annual-universe/2026/20261128-192350",
  "check": {
    "same_members": true,
    "same_order": true,
    "max_adv20_relative_diff": 0.0,
    "only_in_rebuild": [],
    "only_in_live": [],
    "identical_file": true
  }
}

代码验证227 passed；第一阶段真实dryrun和安装按用户要求留在周一收盘后，尚未执行。未修改实盘、未下单。
