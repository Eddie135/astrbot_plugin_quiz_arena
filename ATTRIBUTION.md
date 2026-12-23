# 题库来源与许可（ATTRIBUTION）

本插件自带的题库由多个公开数据源整理、改写、翻译而来，也包含大量自编题。
各题库文件内的 `source` 字段与每题 `src` / `source_url` 字段记录了来源，汇总如下。

| 题库 | 主要来源 | 许可 | 使用方式 |
|---|---|---|---|
| 动漫 `anime` | 自编为主；参考 ACG-SimpleQA、comic-eval-benchmark、萌娘百科（核对） | MIT / Apache-2.0 / CC BY-NC-SA 4.0（仅核对） | 改用自编题面与干扰项；核对用来源不搬运原文 |
| 二次元 `acg` | 自编为主；参考 ACG-SimpleQA、藏海 canghai（核对） | MIT | 同上 |
| 游戏 `games` | 自编为主；参考 ACG-SimpleQA（游戏类）、藏海 canghai（核对） | MIT | 同上 |
| 最终幻想14 `ff14` | 自编；名称以 `InfSein/ffxiv-datamining-mixed` 国服 `chs` CSV 核对；参考 FFXIV 中文维基（灰机） | 游戏数据版权归 Square Enix；维基 CC BY-NC-SA 4.0 | 仅引用名称与客观事实；非官方，与 Square Enix 无关 |
| 中国历史 `cn_history` | 自编为主；参考 CMMLU `chinese_history`、`anthonyhann/chinese-history` | CC BY-NC-4.0 / CC0 | 自编题面；CMMLU 仅作难度参照 |
| 世界通识 `world_common` | 自编；部分译自 OpenTDB；参考 Chinese-SimpleQA、Wikidata | CC BY-SA 4.0 / CC BY-NC-SA 4.0 / CC0 | 英文题翻译为中文并使用通行译名 |

## 说明

1. 涉及 **CC BY-NC-SA / CC BY-NC** 的来源，本插件仅作非商业的群内娱乐与学习用途，并按许可署名；若将本插件或其题库用于商业用途，请自行移除或替换这些来源的内容。
2. `OpenTDB` 内容按 CC BY-SA 4.0 署名：<https://opentdb.com>。
3. `ACG-SimpleQA`（MIT）：<https://github.com/prnake/ACG-SimpleQA>。
4. `comic-eval-benchmark`（Apache-2.0）：<https://huggingface.co/datasets/gctian/comic-eval-benchmark>。
5. `Chinese-SimpleQA`（CC BY-NC-SA 4.0）：<https://huggingface.co/datasets/OpenStellarTeam/Chinese-SimpleQA>。
6. `CMMLU`（CC BY-NC-4.0）：<https://github.com/haonan-li/CMMLU>。
7. `anthonyhann/chinese-history`（CC0）：<https://github.com/anthonyhann/chinese-history>。
8. `InfSein/ffxiv-datamining-mixed`：<https://github.com/InfSein/ffxiv-datamining-mixed>；《最终幻想14》中文维基（灰机）：<https://ff14.huijiwiki.com>。
9. 萌娘百科（CC BY-NC-SA 4.0）：<https://zh.moegirl.org.cn>，仅用于事实核对与译名确认。

## 商标与免责声明

《最终幻想14》（FINAL FANTASY XIV）及相关名称、角色、物品名称的版权与商标归 Square Enix 及其关联公司所有。
本插件为非官方的爱好者作品，与 Square Enix 无任何关联，亦未获其认可或赞助。
