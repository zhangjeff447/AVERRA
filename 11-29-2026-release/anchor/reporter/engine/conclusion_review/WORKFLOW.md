# Duo Agent 结论审查协议

适用：ETF Dual-Agent v3.2.1 Candidate 与现有 Return First 生产版的研究/审计结论。
权限：独立离线审查；不参与交易。不是新的投资策略，不自动改变现有决策。

## 必须执行的顺序

1. 先写出具体、可证伪的问题及验收口径。策略代码正确、行情可用、历史有效、未来有效、安装成功分别立项，不相互替代。
2. A/B各自形成初稿：结论、资料原始来源、上游数据集、数据日期/可用时间、方法、限制、反例和待证问题。在双方完成前不得交换初稿。现有技术A与宏观B的职责保留。
3. 保存原始初稿的摘要封存。使用review.py的payload/seal_sha256检查内容未变。摘要本身不能证明独立进程或封存时刻；若缺少运行回执，独立执行标为未验证。不得事后编造第二位分析者。
4. 对照原始来源与内容哈希去重。不同网站/供应商可能共享上游；同一数据的不同指标不是独立事实来源。缺少上游信息时标记未知，不推定独立。
5. 交换已封存证据，列出具体冲突。每轮补充新的可追溯资料、可复现计算或反例；说明它解决了哪一个争议。仅改写措辞、重复指标或重复回测不能提高置信度。
6. 每次修订建立新轮次并保存上一轮，记录改变的结论及证据。没有可用新证据时停止循环，保留未解决分歧，不强迫达成一致。
7. 根据完整证据链裁决，不投票、不把一致当正确。review.py只检查完整性、声明的同源关系与分歧，不能验证内容真实性。即使输出AGREEMENT_REQUIRES_INDEPENDENT_VERIFICATION，也必须进一步复核来源、方法和适用范围。
8. 结论报告列明：已证实范围、未解决问题、反证、限制、下一步。不能以本审查输出批准投资策略、实盘切换或交易。

## 输入与执行

每套系统的conclusion_review目录包含相同、独立可运行的review.py与example.synthetic.json。
仅传入明确准备的脱敏离线JSON，不传API Key、.env、账户数据库或原始私人金融报表。

运行：python3 -B review.py example.synthetic.json
结果仅输出到终端；如需保存，请将输出重定向到新的审查文件，保留旧版本。

输入结构：analysts中恰有A/B，各包含payload.claims和seal_sha256；claims项包含id、assessment（SUPPORT/REFUTE/UNKNOWN）、evidence_ids及limitations。
evidence项包含id、content_sha256、upstream_id、source_url、as_of、methodology。
上一轮内容哈希放previous_content_sha256。新增哈希只代表新增材料，不能证明新增独立证据。

摘要算法是UTF-8 JSON、sort_keys=True、separators=(',', ':')、allow_nan=False的SHA256，示例由同目录test_review.py生成。
source_url/as_of/methodology是声明字段，此工具不联网验证。原始证据内容应另存并实算哈希；不能把填写的哈希当作工具已验真。

## 两套系统的专属限制

双ETF：不改frozen、runtime、绩效门槛、风险目标、release/frozen manifest或自然测试窗口；不要为了让B生效而补传绩效证据。行情探针PASS不等于A/B策略有效。将review工具独立放在conclusion_review，不接入候选运行链。

生产版：不改agent/、config/、LaunchAgent、账本、审批、报告发送或交易入口。工具放在audit/conclusion_review，手动离线使用。历史最高终值只支持该口径下的历史观察，不证明未来或税后优势。相同数据、相同回测引擎的重复结果只证明可重复，须另验数据和计算。

## 不变性与回滚

原交易文件和服务配置的变更前哈希在before.json，变更后在after.json；verification.json记录逐文件比较。哈希不变证明原文件未修改，不代表本轮重新验证了实盘执行或收益。
回滚只需移除新增的两个conclusion_review目录；它们没有注册服务、执行订单、发送通知或写入金融账本。不要恢复或覆盖金融数据库。


## 2026-10-23：完整仅分析入口已接入

同目录pipeline.py现在自动调用既有真实A/B分析进程，检查双方封存回执，并自动调用本审查工具。它不会调用行情采集、券商、订单规划或模拟成交入口。

参数：--candidate 指向原冻结候选；--input 为明确准备的公开缓存快照；--output 必须为新目录；补证轮次另传--previous 指向上一轮conclusion-review.json。

快照包含a/b各自输入、current_signal（仅用于原融合封存的参考信号）、slot_key、observed_cutoff、run_kind，以及b_source_date和b_raw_root。b_source_date用于原始宏观文件定位，不改变数据的真实可用时间；B以原有quality.admission校验原始哈希和字段后才进入自己的进程。不得填未来时间或将当前缓存伪装历史当时已知数据。

命令行入口会拒绝网络、输出目录外写入/SQLite连接和任意子进程，只允许原独立分析worker。各轮用新目录保存，缺少新证据时返回STOP_NO_NEW_EVIDENCE。

真实缓存验证与最终结果：work/etf-duo-analysis-integration-20261023/RESULT.md。最终审查文件为该目录verified-supplement/conclusion-review.json。

这是完整分析入口的自动串联，未加入生产或Shadow自动调度。原交易逻辑不读取本工具输出，原冻结发布文件也未修改。
