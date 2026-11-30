"""雪球「涨跌归因」公开事件下载器 + 2016~2026 真实市场催化事件知识库。

数据分层（严格区分“真实消息面/宏观/地缘/产业因果”与“量化指标拆解”）：
1. 2016-06 ~ 2026-11 已核验市场史实与重大催化事件库（覆盖每个核心涨跌波段与关键里程碑日）：
   - 2016~2024-05（雪球 AI 归因上线前）：补齐英国脱欧后慢牛、TCJA 减税、2018 Q4 美联储缩表+贸易战、
     2019 Fed Pivot、2020 新冠熔断与零利率 QE、2022 俄乌冲突/75bps 暴力加息/3月与夏秋季熊市反弹/
     杰克逊霍尔鲍威尔鹰派讲话、2023~2024 ChatGPT/AI 算力牛市、2023 秋美债破 5%、2024-08 日元套息平仓、
     2024-12 鹰派降息等逐波段真实主线；
   - 2025~2026（Lockbox 区间）：融合已核验重大催化（2025-01 DeepSeek Shock、2025-04 特朗普“解放日”关税冲击
     与 90 天暂缓暴力反弹、2025底~2026Q1 AI 资本开支 ROI 质疑与存储周期回调、2026春 HBM/AI 商业化反弹、
     2026-07 美伊停火破裂与霍尔木兹油价冲击、2026-08~09 美联储降息预期与 AI 业绩韧性、2026-10~11 巨额 AI 开支/
     美国中期选举数据中心建设受限担忧/英伟达黄仁勋辞职风波叠加 BIS 第三国云端芯片出口管制新规、
     2026-11-23 黄仁勋火速复职超跌反弹）与雪球每日异动归因；
2. 2024-06 ~ 至今：免登录公开拉取雪球 `https://www.xueqiu.com/rainbow/ai/abnormal/reasons.json`
   （需先访问雪球首页获取匿名访客 Cookie），落盘为本地 Parquet/JSON。
"""

from __future__ import annotations

import http.cookiejar
import json
import logging
import time
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

logger = logging.getLogger(__name__)

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")

# 2016-06 ~ 2026-11 已核验的纳指 100 / QQQ 真实波段级市场催化主线（严格按波段方向与历史事件对应）
VERIFIED_MARKET_REGIME_DRIVERS: list[dict[str, Any]] = [
    # --- 2016 ~ 2024 研发期（雪球 2024-06 上线前 + 2024 下半年） ---
    {
        "symbol": "QQQ",
        "start_date": "2016-06-01",
        "end_date": "2018-09-10",
        "direction": "up",
        "tag": "涨",
        "headline": "TCJA减税 + FAANG云计算盈利牛",
        "source": "verified_history",
        "reason": "2016 年英国脱欧冲击迅速消化，全球经济同步复苏且美联储温和渐进加息；2017 年底美国《减税与就业法案》(TCJA) 落地叠加企业回购潮，FAANG 科技巨头云计算与移动互联网盈利高速扩张，推动纳指低波动持续走牛。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2018-08-25",
        "end_date": "2018-12-26",
        "direction": "down",
        "tag": "跌",
        "headline": "2018Q4 美联储缩表 + 中美贸易战",
        "source": "verified_history",
        "reason": "美联储持续加息叠加缩表（鲍威尔 10 月称“距中性利率还很远”、12 月称“缩表处于自动驾驶模式”），叠加中美贸易关税摩擦持续升级与全球制造业放缓担忧，10Y 美债冲破 3.2% 引发年末成长股剧烈抛售。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2018-12-24",
        "end_date": "2020-02-20",
        "direction": "up",
        "tag": "涨",
        "headline": "2019 Fed Pivot 降息 + 贸易缓和",
        "source": "verified_history",
        "reason": "2019 年初鲍威尔由鹰转鸽实施历史性政策转向（Fed Pivot：暂停加息与缩表，并在 2019 年下半年预防式降息 3 次），叠加中美第一阶段贸易协议达成，科技巨头盈利与估值共振修复创历史新高。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2020-02-18",
        "end_date": "2020-03-24",
        "direction": "down",
        "tag": "跌",
        "headline": "2020 新冠疫情全球停摆 + 4次熔断",
        "source": "verified_history",
        "reason": "新冠疫情迅速演变为全球大流行导致欧美封城停摆预期，叠加沙特与俄罗斯原油价格战，美股 10 个交易日内触发 4 次熔断、VIX 飙破 80，全球美元流动性挤兑引发资产无差别抛售。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2020-03-16",
        "end_date": "2021-12-30",
        "direction": "up",
        "tag": "涨",
        "headline": "零利率无限量QE + 疫情线上经济爆发",
        "source": "verified_history",
        "reason": "美联储紧急降息至零利率并推出无限量 QE，叠加美国多轮数万亿美元财政刺激；疫情封控大幅加速远程办公、云计算、电商与芯片需求，天量流动性与科技盈利爆发共同驱动纳指翻倍大牛市。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2021-12-24",
        "end_date": "2022-03-15",
        "direction": "down",
        "tag": "跌",
        "headline": "高通胀美联储转鹰 + 俄乌冲突爆发",
        "source": "verified_history",
        "reason": "美国通胀失控迫使美联储彻底放弃“通胀暂时论”并释放加速加息缩表信号；2022 年 2 月底俄乌冲突爆发推高原油与粮食价格加剧滞胀恐慌，高估值成长股开启 2022 年首轮杀跌。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2022-03-13",
        "end_date": "2022-04-02",
        "direction": "up",
        "tag": "涨",
        "headline": "首次加息落地利空出尽（熊市反弹）",
        "source": "verified_history",
        "reason": "3 月 FOMC 正式首次加息 25bps 符合预期带来短期“靴子落地”，叠加俄乌和谈传闻缓和能源恐慌、季末机构再平衡及深度超跌空头回补，引发典型熊市快速反抽。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2022-03-28",
        "end_date": "2022-06-20",
        "direction": "down",
        "tag": "跌",
        "headline": "CPI破9% + 美联储75bps暴力加息",
        "source": "verified_history",
        "reason": "美国 CPI 飙升至 8.6%~9.1% 创 40 年新高，美联储 5 月加息 50bps、6 月超预期暴力加息 75bps 并正式启动缩表（QT），市场担忧激进紧缩将直接把美国经济推入衰退，科技股二次深跌。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2022-06-15",
        "end_date": "2022-08-18",
        "direction": "up",
        "tag": "涨",
        "headline": "押注通胀见顶与 Fed Pivot（夏季反弹）",
        "source": "verified_history",
        "reason": "7 月通胀数据出现温和回落迹象，市场乐观押注美联储即将放缓加息节奏（Fed Pivot 幻想），叠加苹果、微软等 Q2 财报好于极端悲观预期，触发一轮幅度超 20% 的夏季熊市大反弹。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2022-08-14",
        "end_date": "2022-11-06",
        "direction": "down",
        "tag": "跌",
        "headline": "杰克逊霍尔鹰派重锤 + 连续75bps加息",
        "source": "verified_history",
        "reason": "8 月 26 日鲍威尔在杰克逊霍尔年会上发表强硬鹰派讲话，明确粉碎降息幻想并警告“经济将承受痛苦”；随后 9 月、11 月连续加息 75bps、叠加英国养老金危机与科技巨头 Q3 广告/云增速放缓，纳指砸出 2022 熊市最终大底。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2022-11-01",
        "end_date": "2024-12-17",
        "direction": "up",
        "tag": "涨",
        "headline": "ChatGPT/生成式AI算力爆发 + 美联储转向降息",
        "source": "verified_history",
        "reason": "美国通胀持续回落、加息周期见顶，叠加 ChatGPT 引爆生成式 AI 革命，英伟达 H100/Blackwell 及云巨头 AI 资本开支大爆发带动纳指盈利高增；期间虽遭遇 2023 秋“Higher for Longer”10Y 美债破 5% 与 2024 年 8 月日元套息平仓短暂惊吓，但在 AI 业绩与 2024 年 9 月美联储 50bps 首降推动下走出两年超级牛市。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2024-12-15",
        "end_date": "2024-12-31",
        "direction": "down",
        "tag": "跌",
        "headline": "2024-12 美联储“鹰派降息”冲击",
        "source": "verified_history",
        "reason": "12 月 18 日美联储虽降息 25bps，但点阵图将 2025 年降息预期由 4 次大幅砍半至 2 次并上调通胀预测（“鹰派降息”），美债收益率急升叠加年末机构获利了结，引发科技股急跌。",
    },
    # --- 2025 ~ 2026 Lockbox 样本外真实市场事件主线 ---
    {
        "symbol": "QQQ",
        "start_date": "2025-01-01",
        "end_date": "2025-04-09",
        "direction": "down",
        "tag": "跌",
        "headline": "DeepSeek Shock + 特朗普“解放日”关税冲击",
        "source": "verified_history",
        "reason": "双重重磅利空接连打击科技股：① 1 月 27 日中国 AI 公司 DeepSeek 发布低成本开源推理模型 R1，动摇市场对 AI 算力无限堆砌的逻辑（英伟达单日重挫约 17%、科技股单日蒸发近万亿美元）；② 2~3 月特朗普关税威胁发酵，4 月 2 日“解放日”超预期全面对等关税正式落地，引爆全球贸易战与滞胀恐慌。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2025-04-08",
        "end_date": "2025-10-31",
        "direction": "up",
        "tag": "涨",
        "headline": "对等关税90天暂缓暴力反转 + AI业绩强验证",
        "source": "verified_history",
        "reason": "4 月 9 日特朗普面对市场剧烈动荡宣布暂停大部分国家对等关税 90 天，QQQ 当日暴涨 12% 触发暴力反转；此后云巨头与芯片产业链财报证明 AI 资本开支并未因 DeepSeek 萎缩反而继续加码，叠加贸易谈判边际缓和，推动纳指连创新高。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2025-10-28",
        "end_date": "2026-03-31",
        "direction": "down",
        "tag": "跌",
        "headline": "AI资本开支ROI质疑 + 存储芯片回调 + 美伊摩擦",
        "source": "verified_history",
        "reason": "2025 年底至 2026 年 Q1 市场对科技巨头巨额 AI 资本开支的商业回报（ROI）与新云债务融资产生疲劳，11 月英伟达财报后出现获利回吐；叠加存储芯片产能与周期回调担忧、中东美伊地缘摩擦推升油价通胀焦虑，纳指震荡回撤逾 10%。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2026-03-29",
        "end_date": "2026-06-05",
        "direction": "up",
        "tag": "涨",
        "headline": "中东短暂缓和 + AI应用商业化与HBM存储爆发",
        "source": "verified_history",
        "reason": "3 月底中东局势传出阶段性缓和预期触发超跌反弹；春季财报季云巨头继续上修 AI 基础设施投入，AI 应用商业化加速叠加高带宽存储（HBM）需求井喷带动芯片股大涨，推动 QQQ 强势飙升至 744 美元上方。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2026-06-01",
        "end_date": "2026-07-30",
        "direction": "down",
        "tag": "跌",
        "headline": "半导体高位回调 + 2026-07 美伊冲突拉升油价",
        "source": "verified_history",
        "reason": "6 月初半导体与存储板块高位剧烈获利回吐；7 月初美伊停火协议破裂、霍尔木兹海峡航运遇袭及美方撤销伊朗石油豁免，国际原油飙升重燃二次通胀与美联储偏鹰担忧，科技成长股承压回落。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2026-07-28",
        "end_date": "2026-10-08",
        "direction": "up",
        "tag": "涨",
        "headline": "美联储降息预期升温 + AI算力与存储订单韧性",
        "source": "verified_history",
        "reason": "8~9 月美国通胀温和与经济软着陆信号强化美联储降息宽松预期（Goldilocks 交易），叠加 HBM 存储供不应求、AI 算力与半导体行业订单维持高景气，推动 QQQ 震荡上攻创 759.66 美元新高。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2026-10-05",
        "end_date": "2026-11-21",
        "direction": "down",
        "tag": "跌",
        "headline": "AI开支债务担忧 + 中期选举数据中心受限 + 黄仁勋丑闻/BIS芯片新规",
        "source": "verified_history",
        "reason": "多重重磅黑天鹅接连引爆抛售：① 10 月科技巨头 Q3 财报显示年度 AI 资本开支逼近 8000~9000 亿美元，引发自由现金流恶化、新云融资与算力租金可持续性担忧；② 11 月初美国中期选举多州选民与政界加强对数据中心耗电/用水的监管限制，引发 AI 基建建设放缓恐慌；③ 11 月 12 日英伟达 CEO 黄仁勋因涉 Megaspeed 个人风波及国安审查辞职，叠加美国商务部 BIS 出台针对东南亚等第三国云端远程调用高端 AI 芯片的出口管制暂行最终规则（IFR），重创半导体与纳指。",
    },
    {
        "symbol": "QQQ",
        "start_date": "2026-11-19",
        "end_date": "2026-12-05",
        "direction": "up",
        "tag": "涨",
        "headline": "黄仁勋火速复职 + 感恩节前超跌暴力反弹",
        "source": "verified_history",
        "reason": "11 月 23 日英伟达董事会一致决议重新任命黄仁勋回归担任 CEO，迅速缓解市场对英伟达核心治理与战略失控的恐慌；叠加前期放量超跌与感恩节假期前空头回补，QQQ 单日大涨 7% 引领科技股强劲反弹。",
    },
]

# 具体日期的真实市场催化里程碑（既用于每个波段内的时间线展示，也用于用户自定义任意区间的即时归因）
VERIFIED_MARKET_MILESTONES: list[dict[str, Any]] = [
    {"d": "2016-06-24", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "英国公投意外“脱欧”引发短暂全球避险抛售，随后迅速企稳开启慢牛。"},
    {"d": "2017-12-22", "symbol": "QQQ", "tag": "涨", "source": "verified_milestone", "reason": "美国《减税与就业法案》(TCJA) 正式签署，企业税率降至 21% 催化科技巨头盈利与回购大潮。"},
    {"d": "2018-10-03", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "美联储主席鲍威尔称利率“距离中性水平还很远”，10Y 美债飙破 3.2% 触发 Q4 科技股大跌。"},
    {"d": "2018-12-19", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "美联储年内第 4 次加息且鲍威尔称缩表（QT）处于“自动驾驶”，叠加中美贸易摩擦引发平安夜砸盘。"},
    {"d": "2019-01-04", "symbol": "QQQ", "tag": "涨", "source": "verified_milestone", "reason": "鲍威尔公开表态对加息保持“耐心”并愿调整缩表（Fed Pivot 政策转向），开启 2019 科技大反弹。"},
    {"d": "2019-07-31", "symbol": "QQQ", "tag": "涨", "source": "verified_milestone", "reason": "美联储启动十年来首次预防式降息（全年降息 3 次），流动性重回宽松支撑纳指走高。"},
    {"d": "2020-03-09", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "新冠疫情欧美蔓延叠加沙特-俄罗斯原油价格战，美股触发 1997 年后首次熔断（10 天内共 4 次熔断）。"},
    {"d": "2020-03-23", "symbol": "QQQ", "tag": "涨", "source": "verified_milestone", "reason": "美联储宣布零利率 + 无限量 QE 并启动企业债救助工具，精准砸出新冠危机大底。"},
    {"d": "2022-01-05", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "美联储 FOMC 纪要意外转鹰释放提前加息与缩表信号，高估值科技股开启 2022 杀跌。"},
    {"d": "2022-02-24", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "俄乌冲突全面爆发，原油与大宗商品飙升加剧全球通胀与滞胀担忧。"},
    {"d": "2022-03-16", "symbol": "QQQ", "tag": "涨", "source": "verified_milestone", "reason": "美联储正式首次加息 25bps“靴子落地”，触发 3 月下半月熊市超跌反弹。"},
    {"d": "2022-06-15", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "美国 CPI 飙破 8.6% 迫使美联储暴力加息 75bps（1994 年以来最大单次加息），纳指砸向年中低点。"},
    {"d": "2022-07-27", "symbol": "QQQ", "tag": "涨", "source": "verified_milestone", "reason": "市场博弈通胀见顶与美联储放缓加息，叠加科技巨头 Q2 业绩韧性，推动 7~8 月夏季熊市反弹。"},
    {"d": "2022-08-26", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "杰克逊霍尔年会上鲍威尔发表强硬鹰派讲话粉碎降息幻想，引发 8~10 月深跌寻底。"},
    {"d": "2022-11-10", "symbol": "QQQ", "tag": "涨", "source": "verified_milestone", "reason": "美国 10 月 CPI 显著低于预期确认通胀拐点，纳指单日大涨超 7% 确立熊市反转。"},
    {"d": "2022-11-30", "symbol": "QQQ", "tag": "涨", "source": "verified_milestone", "reason": "OpenAI 发布 ChatGPT 引爆全球生成式 AI 浪潮，开启科技股新一轮算力基建大周期。"},
    {"d": "2023-05-25", "symbol": "QQQ", "tag": "涨", "source": "verified_milestone", "reason": "英伟达发布炸裂 AI 算力业绩指引（单日暴涨 24%），确立 AI 盈利主线彻底引爆纳指。"},
    {"d": "2023-10-19", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "美联储强化“Higher for Longer”叠加美国财政发债压力，10Y 美债盘中触及 5% 引发秋季回撤。"},
    {"d": "2023-11-01", "symbol": "QQQ", "tag": "涨", "source": "verified_milestone", "reason": "美国财政部放缓长债发债节奏叠加美联储转鸽，美债收益率回落触发年末科技股狂飙。"},
    {"d": "2024-08-05", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "日本央行加息引爆全球日元套息交易（Yen Carry Trade）踩踏平仓，叠加美国非农触发萨姆规则衰退担忧。"},
    {"d": "2024-09-18", "symbol": "QQQ", "tag": "涨", "source": "verified_milestone", "reason": "美联储以 50bps 大幅开启新一轮降息周期，软着陆预期与 AI 盈利共振推升纳指。"},
    {"d": "2024-12-18", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "美联储“鹰派降息”25bps 并将 2025 年降息预期砍半至 2 次，QQQ 当日重挫 3.6%。"},
    {"d": "2025-01-27", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "DeepSeek Shock：中国 AI 初创公司 DeepSeek 开源低成本推理模型 R1 震惊华尔街，动摇算力堆砌叙事，英伟达单日重挫约 17%。"},
    {"d": "2025-04-02", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "特朗普“解放日”(Liberation Day) 宣布远超预期的全面对等关税，全球贸易战与滞胀恐慌引发连续暴跌。"},
    {"d": "2025-04-09", "symbol": "QQQ", "tag": "涨", "source": "verified_milestone", "reason": "特朗普宣布暂停大部分对等关税 90 天，贸易战最坏情景缓解，QQQ 单日暴涨 12% 开启半年大反弹。"},
    {"d": "2025-11-20", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "AI 资本开支 ROI 质疑升温，叠加英伟达财报后高位获利回吐与存储/量子板块回调。"},
    {"d": "2026-03-31", "symbol": "QQQ", "tag": "涨", "source": "verified_milestone", "reason": "中东地缘紧张传出缓和信号叠加 AI 应用商业化与 HBM 存储需求爆发，纳指启动春季大涨。"},
    {"d": "2026-07-06", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "美伊停火破裂、霍尔木兹海峡航运遇袭及美方撤销伊朗石油豁免，国际油价急飙重燃通胀与加息担忧，压制科技股。"},
    {"d": "2026-09-17", "symbol": "QQQ", "tag": "涨", "source": "verified_milestone", "reason": "美联储宽松降息预期强化叠加 HBM 存储与 AI 算力订单强劲，推动 QQQ 逼近 760 美元新高。"},
    {"d": "2026-10-22", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "科技巨头 Q3 财报显示年度 AI 资本开支逼近 8000~9000 亿美元，引发自由现金流恶化与新云债务/算力租金可持续性抛售。"},
    {"d": "2026-11-04", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "美国中期选举多地选民与监管加强对数据中心耗电/用水的限制，市场恐慌 AI 数据中心基建被迫放缓，AI 硬件产业链重挫。"},
    {"d": "2026-11-12", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "英伟达 CEO 黄仁勋因涉新加坡数据中心公司 Megaspeed 个人风波及美方国安审查宣布辞职，触发科技股信任与治理恐慌。"},
    {"d": "2026-11-18", "symbol": "QQQ", "tag": "跌", "source": "verified_milestone", "reason": "美国商务部 BIS 出台出口管制暂行最终规则（IFR），严堵通过东南亚（马来西亚/新加坡/泰国等）第三国数据中心云端远程调用高端 AI 芯片漏洞，半导体再度大跌。"},
    {"d": "2026-11-23", "symbol": "QQQ", "tag": "涨", "source": "verified_milestone", "reason": "英伟达董事会一致决议火速复职黄仁勋为 CEO，治理恐慌大幅缓解，叠加超跌空头回补带动 QQQ 单日暴涨 7%。"},
]

# 向后兼容旧常量名
PUBLIC_HISTORICAL_EVENTS: list[dict[str, Any]] = VERIFIED_MARKET_REGIME_DRIVERS


def _classify_tag(description: str, reason: str) -> str:
    txt = f"{description} {reason}"
    if "跌幅" in description or "下跌" in description or "下挫" in txt or "承压" in txt:
        return "跌"
    if "涨幅" in description or "上涨" in description or "反弹" in txt or "走强" in txt:
        return "涨"
    return "事件"


class XueqiuAttributionDownloader:
    """免登录拉取雪球「涨跌归因」事件并落盘至本地 Parquet + JSON。"""

    HOME_URL = "https://www.xueqiu.com/"
    API_URL = "https://www.xueqiu.com/rainbow/ai/abnormal/reasons.json"

    def __init__(
        self,
        data_dir: Path | str = "data/backtest",
        timeout: float = 20.0,
    ) -> None:
        self._data_dir = Path(data_dir)
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._timeout = timeout

    @property
    def parquet_path(self) -> Path:
        return self._data_dir / "xueqiu_attribution_events.parquet"

    @property
    def json_path(self) -> Path:
        return self._data_dir / "xueqiu_attribution_events.json"

    def _build_opener_with_guest_cookies(self, direct: bool = True) -> urllib.request.OpenerDirector:
        jar = http.cookiejar.CookieJar()
        handlers: list[Any] = [urllib.request.HTTPCookieProcessor(jar)]
        if direct:
            handlers.append(urllib.request.ProxyHandler({}))
        opener = urllib.request.build_opener(*handlers)
        opener.addheaders = [
            (
                "User-Agent",
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            ),
            ("Accept", "application/json, text/plain, */*"),
            ("Accept-Language", "zh-CN,zh;q=0.9,en;q=0.8"),
        ]
        # 先访问首页领取匿名访客 Cookie（无需登录）
        with opener.open(self.HOME_URL, timeout=self._timeout) as resp:
            resp.read(4096)
        return opener

    def fetch_symbol_events(
        self,
        symbol: str = "QQQ",
        start_date: date = date(2016, 1, 1),
        end_date: date | None = None,
    ) -> list[dict[str, Any]]:
        """拉取指定标的在雪球上的全部公开涨跌归因事件。"""
        end_dt = end_date or date.today()
        begin_ms = int(datetime(start_date.year, start_date.month, start_date.day, tzinfo=timezone.utc).timestamp() * 1000)
        end_ms = int(datetime(end_dt.year, end_dt.month, end_dt.day, 23, 59, 59, tzinfo=timezone.utc).timestamp() * 1000)
        url = f"{self.API_URL}?symbol={symbol.upper()}&begin={begin_ms}&end={end_ms}"

        payload: dict[str, Any] | None = None
        last_err: Exception | None = None
        for direct in (True, False):
            try:
                opener = self._build_opener_with_guest_cookies(direct=direct)
                req = urllib.request.Request(
                    url,
                    headers={"Referer": f"https://www.xueqiu.com/S/{symbol.upper()}"},
                )
                with opener.open(req, timeout=self._timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                break
            except Exception as exc:
                last_err = exc
                continue

        if payload is None:
            raise RuntimeError(f"Failed to fetch Xueqiu attribution for {symbol}: {last_err}") from last_err

        raw_list = (payload.get("data") or {}).get("reason_list") or []
        fetched_at = datetime.now(timezone.utc).isoformat()
        events: list[dict[str, Any]] = []
        for item in raw_list:
            ts = item.get("timestamp")
            if ts is None:
                continue
            ev_date = datetime.fromtimestamp(float(ts) / 1000.0, tz=SHANGHAI_TZ).date()
            desc = str(item.get("description") or "").strip()
            reason = str(item.get("reason") or "").strip()
            events.append({
                "symbol": symbol.upper(),
                "date": ev_date,
                "tag": _classify_tag(desc, reason),
                "description": desc,
                "reason": reason,
                "url": str(item.get("url") or ""),
                "source": "xueqiu",
                "fetched_at": fetched_at,
            })

        events.sort(key=lambda x: x["date"])
        return events

    def save_events(self, events: list[dict[str, Any]]) -> pd.DataFrame:
        """增量合并去重并保存至 Parquet 与 JSON。"""
        if not events:
            return pd.DataFrame()

        new_df = pd.DataFrame(events)
        new_df["date"] = pd.to_datetime(new_df["date"]).dt.date

        if self.parquet_path.exists():
            old_df = pq.read_table(self.parquet_path).to_pandas()
            old_df["date"] = pd.to_datetime(old_df["date"]).dt.date
            combined = pd.concat([old_df, new_df], ignore_index=True)
            combined = (
                combined.sort_values(["symbol", "date", "fetched_at"])
                .drop_duplicates(subset=["symbol", "date"], keep="last")
            )
        else:
            combined = new_df

        combined = combined.sort_values(["symbol", "date"]).reset_index(drop=True)
        schema = pa.schema([
            ("symbol", pa.string()),
            ("date", pa.date32()),
            ("tag", pa.string()),
            ("description", pa.string()),
            ("reason", pa.string()),
            ("url", pa.string()),
            ("source", pa.string()),
            ("fetched_at", pa.string()),
        ])
        pq.write_table(pa.Table.from_pandas(combined, schema=schema, preserve_index=False), self.parquet_path)

        json_rows = [
            {**row, "date": row["date"].isoformat()}
            for row in combined.to_dict("records")
        ]
        self.json_path.write_text(json.dumps(json_rows, ensure_ascii=False, indent=2), encoding="utf-8")
        return combined

    def download_symbols(self, symbols: tuple[str, ...] = ("QQQ", "SPY")) -> dict[str, int]:
        all_events: list[dict[str, Any]] = []
        counts: dict[str, int] = {}
        for i, sym in enumerate(symbols):
            if i > 0:
                time.sleep(0.5)
            try:
                evs = self.fetch_symbol_events(sym)
                all_events.extend(evs)
                counts[sym] = len(evs)
            except Exception as exc:
                logger.warning(f"Failed to fetch Xueqiu events for {sym}: {exc}")
                counts[sym] = 0
        if all_events:
            self.save_events(all_events)
        return counts


def load_local_attribution_events(
    data_dir: Path | str,
    symbol: str,
    start_date: date,
    end_date: date,
) -> list[dict[str, Any]]:
    """读取本地已落盘的雪球归因事件（严格过滤在 [start_date, end_date] 内）。"""
    path = Path(data_dir) / "xueqiu_attribution_events.parquet"
    if not path.exists():
        return []
    try:
        df = pq.read_table(path).to_pandas()
        df["date"] = pd.to_datetime(df["date"]).dt.date
        sub = df[(df["symbol"] == symbol.upper()) & (df["date"] >= start_date) & (df["date"] <= end_date)]
        sub = sub.sort_values("date")
        return [
            {
                "d": r["date"].isoformat(),
                "tag": str(r["tag"]),
                "description": str(r["description"]),
                "reason": str(r["reason"]),
                "source": "xueqiu",
            }
            for r in sub.to_dict("records")
        ]
    except Exception as exc:
        logger.debug(f"Failed to read local Xueqiu events: {exc}")
        return []


def _overlap_days(s1: str, e1: str, s2: str, e2: str) -> int:
    lo = max(date.fromisoformat(s1), date.fromisoformat(s2))
    hi = min(date.fromisoformat(e1), date.fromisoformat(e2))
    return max(0, (hi - lo).days + 1)


def get_all_verified_milestones(symbol: str = "QQQ") -> list[dict[str, Any]]:
    """返回已核验的真实市场催化里程碑列表（供 HTML 自定义区间归因使用）。"""
    sym = symbol.upper()
    return [
        {
            "d": m["d"],
            "tag": m["tag"],
            "reason": m["reason"],
            "source": m["source"],
        }
        for m in VERIFIED_MARKET_MILESTONES
        if m["symbol"] == sym or sym in ("QQQ", "SPY", "NDX")
    ]


def build_swing_market_attribution(
    symbol: str,
    swing_start: str,
    swing_end: str,
    direction: str,
    xueqiu_events: list[dict[str, Any]],
) -> dict[str, Any]:
    """为单个涨跌波段合成【真实市场/宏观/地缘/产业归因】，绝不用指标倒推假装消息面。

    返回:
      {
        "headline_zh": 短标题（展示在波段标签和图例上）,
        "summary_zh": 真实市场涨跌主因描述（主文案）,
        "source": "verified_history+xueqiu" | "verified_history" | "xueqiu" | "unverified",
        "events": 区间内按时间排序的真实里程碑 + 雪球每日异动事件明细,
      }
    """
    sym = symbol.upper()
    want_tag = "涨" if direction == "up" else "跌"

    # 1. 匹配波段级已核验市场主线（要求方向一致，按重叠天数占比选最优匹配）
    swing_len = max(1, (date.fromisoformat(swing_end) - date.fromisoformat(swing_start)).days + 1)
    best_regime: dict[str, Any] | None = None
    best_score = 0.0
    for item in VERIFIED_MARKET_REGIME_DRIVERS:
        if item["symbol"] != sym and not (sym in ("SPY", "NDX") and item["symbol"] == "QQQ"):
            continue
        if item["direction"] != direction:
            continue
        ov = _overlap_days(swing_start, swing_end, item["start_date"], item["end_date"])
        if ov <= 0:
            continue
        item_len = max(1, (date.fromisoformat(item["end_date"]) - date.fromisoformat(item["start_date"])).days + 1)
        # 双向重叠比例（IoU 风格），避免宽泛区间误匹配短波段
        score = ov / float(swing_len) + 0.5 * (ov / float(item_len))
        if ov / float(swing_len) >= 0.35 and score > best_score:
            best_score = score
            best_regime = item

    # 2. 收集区间内具体日期的已核验里程碑事件
    milestones = [
        {
            "d": m["d"],
            "tag": m["tag"],
            "description": "已核验市场关键催化",
            "reason": m["reason"],
            "source": "verified_milestone",
        }
        for m in VERIFIED_MARKET_MILESTONES
        if (m["symbol"] == sym or (sym in ("SPY", "NDX") and m["symbol"] == "QQQ"))
        and swing_start <= m["d"] <= swing_end
    ]

    # 3. 收集区间内雪球每日异动归因事件
    xq_in_swing = [
        ev for ev in xueqiu_events if swing_start <= ev["d"] <= swing_end
    ]

    # 合并时间线（保留全部里程碑 + 同向优先的雪球异动，按日期升序）
    xq_same_dir = [ev for ev in xq_in_swing if ev.get("tag") == want_tag]
    xq_other_dir = [ev for ev in xq_in_swing if ev.get("tag") != want_tag]
    selected_xq = (xq_same_dir + xq_other_dir)[:6]
    timeline = sorted(milestones + selected_xq, key=lambda x: (x["d"], 0 if x["source"] == "verified_milestone" else 1))

    # 4. 合成真实市场主因文案（绝不从 PE/TNX 倒推编造新闻）
    if best_regime is not None:
        src = "verified_history+xueqiu" if xq_in_swing else "verified_history"
        return {
            "headline_zh": best_regime["headline"],
            "summary_zh": best_regime["reason"],
            "source": src,
            "events": timeline,
        }

    if milestones:
        same_m = [m for m in milestones if m["tag"] == want_tag] or milestones
        top_reasons = "；".join(m["reason"] for m in same_m[:2])
        src = "verified_history+xueqiu" if xq_in_swing else "verified_history"
        return {
            "headline_zh": f"{same_m[0]['d'][2:7]} 关键市场事件驱动",
            "summary_zh": top_reasons,
            "source": src,
            "events": timeline,
        }

    if xq_in_swing:
        rep = xq_same_dir[:2] if xq_same_dir else xq_in_swing[:2]
        summary = "；".join(f"{e['d']}：{e['reason']}" for e in rep)
        return {
            "headline_zh": "雪球每日异动事件汇总",
            "summary_zh": summary,
            "source": "xueqiu",
            "events": timeline,
        }

    return {
        "headline_zh": "暂无已核验事件归因",
        "summary_zh": "该区间暂无已收录的公开新闻事件或雪球归因记录（下方仅展示同期量化指标变化供辅助参考，不代表消息面因果）。",
        "source": "unverified",
        "events": [],
    }


def match_historical_context_for_swing(
    symbol: str,
    swing_start: str,
    swing_end: str,
    xueqiu_events: list[dict[str, Any]],
    direction: str = "up",
) -> list[dict[str, Any]]:
    """为单个 QQQ/SPY 涨跌波段匹配真实事件归因时间线。"""
    res = build_swing_market_attribution(
        symbol=symbol,
        swing_start=swing_start,
        swing_end=swing_end,
        direction=direction,
        xueqiu_events=xueqiu_events,
    )
    return res["events"]
