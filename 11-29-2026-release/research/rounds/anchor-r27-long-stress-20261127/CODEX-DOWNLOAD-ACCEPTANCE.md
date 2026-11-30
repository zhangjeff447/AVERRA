# R27 数据下载交接（Codex）

按00-先读我.md执行原脚本，French三ZIP下载成功；FRED VXNCLS请求多次超时导致原脚本失败，故原data/fetch-report.json及VXNCLS.csv/VIXCLS.csv未生成。原脚本、预注册不修改，失败日志全部保留。没有运行回测或修改实盘。

## 可供研究的实际文件
- data/10_Portfolios_Prior_12_2_Daily_CSV.zip
- data/F-F_Research_Data_Factors_daily_CSV.zip
- data/F-F_Momentum_Factor_daily_CSV.zip
- data/VIX-cboe-original.csv、VXN-cboe-original.csv：指数发布方原CSV。
- data/VIX-yahoo-daily.csv、VXN-yahoo-daily.csv：备用长历史日线，原JSON也保留。
- data/VIX-moomoo-daily.csv、VXN-moomoo-daily.csv：现有quote:read连接按年获取的数据，年度原回包保留在Codex-download-evidence/moomoo-yearly。
- data/fallback-fetch-report.json、data/validation.json、data/moomoo-download-report.json：来源、哈希、覆盖、差异与缺口。

## 重要结论与未完成项
French压缩包CRC、日期行、数值和哈希验证通过。源文件以202609 CRSP数据库生成，实际共同截止日以validation.json各表最后日期为准。源说明组合每日构建，不是预注册里描述的每月重排；收益为百分数且有缺失值标记，不能直接作为小数收益。需在正式研究前澄清，不能擅改预注册。

FRED原文件缺失，不将其他来源改名成FRED。Yahoo VXN覆盖2001-01-23至2026-11-25；VIX覆盖1990-01-02至2026-11-27。与Cboe重叠期在0.011指数点容差下分别14天/11天不同，详情在fallback-fetch-report.json。

Moomoo VIX下载9300条（1990-01-02至2026-11-27）；VXN下载1826条（2019-07-31至2026-11-27）。VXN的2001–2018年度请求成功但数据为空，不能解释为没有波动。最初US.VIX/US.VXN为无效代码，正确为US..VIX/US..VXN；单次num最大370，首次过大参数错误和最后三年的限流失败都保留，按限流后补取成功。

Moomoo VIX与Cboe有1373个重叠日期差异，存在早期日期对齐问题。例如1990-01-02 Moomoo=18.19、Cboe=17.24；不能直接整体平移修正，否则引入未来信息。VXN近期重叠核对结果见专用报告。保持原值，不混接、不自动覆盖源数据。研究应优先使用指数发布方可覆盖部分，早期VXN待进一步来源校验，缺口不回填为零。

本次完成数据采集和质量审查，FRED要求仍未满足，压力回测未开始。研究Excel已登记本轮结果和缺口。无券商、交易、Telegram或自动化修改。
