# 年度名单框架上线准备

尚未安装。正式依赖227 passed；三候选依次安装和各自注入失败回滚演练6项PASS，账本不变。演练使用临时文件、模拟launchctl及未来时间，模拟dryrun标记仅在临时目录；没有生成正式dryrun-code.json。真实matches_live_november必须在11月30日先装1555/MA200后用真实行情核验。

已核对年度代码补丁基线与1555、MA200候选逐项一致；code-freeze.json冻结源文件。周一16:10一次性任务已追加年度代码框架步骤：dryrun --stage code严格true，然后verify 227、install默认code。2027名单不在周一生成或安装。

build_roster --year 2026 --check已成功，same_members=true、same_order=true、identical_file=true、最大ADV相对差=0；原始参考和日线证据在外置盘。Claude交接见CLAUDE-CHECK-2026.md。年底2027任务只在12月31日收盘后至1月3日执行，实际脚本日期门槛要求次日，安排2027-01-01 10:00执行；截止1月4日开盘前。保持原稿不改；缺数据或基线不符则停止报告，不推断替代。
