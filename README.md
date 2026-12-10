# 新能源设计咨询技术标雷同与串通线索审查

面向负责技术把关的设计人员、招采合规人员和复核人员。用一份底稿、两段摘录或多家技术文件，回答三个问题。哪些一致有明确来源？哪项仍需要说明？先调哪一份材料最能改变判断？

先看[两轮测风工作稿示范](docs/walkthrough.md)。三家均使用统一时标，其中两家保留相同的维护备注。补入业主发放表后，备注有了出处，是否采纳同一种数据处理方法仍需另看。

## 如何使用

- **支持文件夹式 Skill 的平台**　将 [review-renewable-design-bids](skills/review-renewable-design-bids/SKILL.md) 所在的完整目录交给平台载入，保持其下 references、assets、agents、scripts 相对位置。只把单个入口文件复制走会丢失参考资料。主机是否自动触发取决于其自身配置。
- **普通对话或文件型助手**　把 [单文件指令稿](portable/review-renewable-design-bids.md) 作为项目指令或会话参考，要求按其中的会谈规则工作。如有输入长度限制，先用主入口并按需补充相关专业或法律文件。没有 Python 也可完成证据复核。
- **与已有单家审查工具并用**　单份技术标相对招标条款的否决、偏离及评分自查交给原工具。跨家同源、同一主体多稿的疑点溯源、项目异常条款与证据复核交给本专家。若同时委托，分别出意见并共用证据号。
- **放入现有仓库**　已有 skills 文件夹时可只合入下方同名子目录，保留既有文件。希望保留示范、测试和单文件版时，将整套内容放入独立子目录。请勿把项目材料、报告、比对结果或真实身份映射一同提交。

## 可以直接怎么问

> 我有四份不同阶段的报告和两个图包，先帮我判断哪些能放在一起比。先别查正文。

> 同一风电框架标，A、B 两家都是讨论稿。只看测风数据的剔除、插补和质量备注，给我最值得回查的两处。缺什么只列关键一件。

> 这次是工程勘察设计招标。旧报告把同一个联系人写成法定串通。请核查人员角色、实际适用的条款和仍缺的证据，别扩展到报价。

> 现在补发统一底图。请沿用 E01，告诉我原来哪部分推断要撤回，还有什么值得查。

## 资料索引

| 文件 | 什么时候读 |
|---|---|
| [主入口](skills/review-renewable-design-bids/SKILL.md) | 每轮先定任务和停止位置 |
| [会谈及版本](skills/review-renewable-design-bids/references/intake.md) | 身份不明、片段、过程稿、框架任务单或新证据 |
| [七组工程专业和三个算例](skills/review-renewable-design-bids/references/engineering.md) | 需核对技术取舍、单位、公式和概算传递 |
| [证据定位与反证](skills/review-renewable-design-bids/references/evidence.md) | 原生文件、转写、电子记录、计数和归因 |
| [法律与项目条款](skills/review-renewable-design-bids/references/law-cn.md) | 需要区分采购制度、法定事实、异常条款和程序后果 |
| [核查记录](skills/review-renewable-design-bids/assets/review.md) | 多家或正式书面交付，按范围删减 |
| [离线文字助手](skills/review-renewable-design-bids/references/usage.md) | 已获准批量检查独立摘录时 |
| [对话验收题](docs/evaluation.md) | 更换模型或更新规则时 |

## 运行合成示例

在仓库根目录用 Python 3.10 以上版本运行。示例只用标准库，PDF 文字层另需 pypdf。两个结果文件应当事先不存在。

```sh
python -B skills/review-renewable-design-bids/scripts/compare.py examples/round1.json --out pairs1.json
python -B skills/review-renewable-design-bids/scripts/compare.py examples/round2.json --out pairs2.json
python -B -m unittest discover -s tests -v
```

两轮各有三对。A 与 B 的第 3 行从没有整行底本匹配变为命中 Q 第 3 行。读原始两句才能识别经改写的相同处理。近似检索参数不代表法律阈值。程序不做 OCR、身份验证、电子取证或法律裁决。**清单中的 scope 仅作记录，程序会读取列明的整个文件。局部授权只提供裁好的独立摘录。**

## 使用边界

法源索引核对日为 2026-12-09。使用时按项目行为时点、采购方式和适用地区核对官方规则，尤其注意跨年生效和到期事项。正式认定由有权主体依程序作出。不得把“没检出”写成“没有串通”。只使用有权查看的材料，不上传原标书到公共仓库或未经批准的服务。

本项目只附虚构案例和公开法规链接。脚本合成回归和对话演练用于核验方法，不代表真实业务识别准确率。
