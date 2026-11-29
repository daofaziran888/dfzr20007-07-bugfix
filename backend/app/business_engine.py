"""水域生态治理调度平台 - 业务规则引擎

提供跨模块数据流转、业务规则判定、阈值校验、角色操作准入等核心业务能力。
所有跨模块流程在此统一管理，各领域服务通过此引擎完成联动。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

# 使用延迟导入而非模块级导入，确保测试 reload 后引用最新数据
def _store():
    from app.store import store as _s
    return _s


# ============================================================
# 业务角色定义
# ============================================================

PERSONA_MODULES = {
    "环保专员": {
        "water_body", "alert_rule", "alert_event", "rectify_order",
        "restore_check", "river_patrol", "wetland", "justice_case", "public_report",
    },
    "检测员": {
        "sample_point", "water_quality", "pollution_src", "discharge_rec", "monitor_stn",
    },
    "治理队长": {
        "rectify_prog", "eco_restore", "algae_ctrl", "sediment",
    },
}


def persona_for_module(module_key: str) -> str | None:
    """返回模块对应的主要角色。"""
    for persona, modules in PERSONA_MODULES.items():
        if module_key in modules:
            return persona
    return None


def modules_for_persona(persona: str) -> set[str]:
    """返回角色可操作的模块集合。"""
    return PERSONA_MODULES.get(persona, set())


# ============================================================
# 预警规则引擎 - 水质超标检测
# ============================================================

def parse_numeric(value: Any) -> float | None:
    """将字符串或数字转为浮点数，转换失败返回 None。"""
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def check_water_quality_threshold(
    water_quality_entry: dict[str, Any],
    alert_rules: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """检测水质记录是否触发预警规则。

    交叉模块流程：水质检测 × 预警规则 → 预警事件
    对每条已确认的预警规则，逐一校验水质指标是否超标。
    返回触发的规则列表（含实际数值）。
    """
    triggered = []
    for rule in alert_rules:
        if rule.get("status") != "已确认":
            continue
        indicator = rule.get("指标名称", "")
        threshold_val = parse_numeric(rule.get("预警阈值"))
        if threshold_val is None:
            continue

        # 根据指标名称匹配水质中的字段
        indicator_map = {
            "pH值": "pH值",
            "溶解氧": "溶解氧",
            "氨氮浓度": "氨氮浓度",
            "藻类密度": "藻类密度",
        }
        field = indicator_map.get(indicator, indicator)
        actual_val = parse_numeric(water_quality_entry.get(field))
        if actual_val is None:
            continue

        # pH值特殊处理：正常范围 6-9，低于6或高于9视为异常
        if indicator == "pH值":
            if actual_val < threshold_val or actual_val > 9.0:
                triggered.append({
                    "rule_id": rule.get("id"),
                    "rule_indicator": indicator,
                    "threshold": threshold_val,
                    "actual_value": actual_val,
                    "trigger_level": rule.get("触发等级", "一般"),
                    "notify_target": rule.get("通知对象", ""),
                })
        elif indicator == "溶解氧":
            # 溶解氧：低于阈值视为异常（越低越差）
            if actual_val < threshold_val:
                triggered.append({
                    "rule_id": rule.get("id"),
                    "rule_indicator": indicator,
                    "threshold": threshold_val,
                    "actual_value": actual_val,
                    "trigger_level": rule.get("触发等级", "一般"),
                    "notify_target": rule.get("通知对象", ""),
                })
        else:
            # 其他指标：超过阈值触发（氨氮等越高越差）
            if actual_val > threshold_val:
                triggered.append({
                    "rule_id": rule.get("id"),
                    "rule_indicator": indicator,
                    "threshold": threshold_val,
                    "actual_value": actual_val,
                    "trigger_level": rule.get("触发等级", "一般"),
                    "notify_target": rule.get("通知对象", ""),
                })
    return triggered


def auto_create_alert_event(
    water_quality_entry: dict[str, Any],
    triggered_rule: dict[str, Any],
) -> dict[str, Any]:
    """根据水质超标自动生成预警事件。

    交叉模块流程：预警规则+水质检测 → 预警事件

    生成的预警会写入实际来源（检测 id、登记编号、规则 id），后续只能按这些
    字段找到关联；同一笔检测的同一规则重复试算时复用原预警，不重复生成。
    """
    from app.services import linkage

    quality_id = int(water_quality_entry.get("id", 0))
    rule_id = triggered_rule.get("rule_id")
    for row in linkage.alerts_for_quality(quality_id):
        if row.get("_source_alert_rule_id") == rule_id:
            return row

    rows = _store().rows("alert_event")
    event_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1

    event = {
        "id": event_id,
        "status": "草稿",
        "pending": True,
        "abnormal": True,
        "超标指标": triggered_rule["rule_indicator"],
        "实测数值": str(triggered_rule["actual_value"]),
        "所属水域": water_quality_entry.get("所属水域", water_quality_entry.get("水域名称", "未知")),
        "触发时刻": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "登记编号": f"ALER-{event_id:04d}",
        "负责人": water_quality_entry.get("负责人", "系统自动"),
        "生效版本": "v1",
        "备注说明": (
            f"自动触发：{triggered_rule['rule_indicator']}实测"
            f"{triggered_rule['actual_value']}，超出阈值{triggered_rule['threshold']}，"
            f"触发等级{triggered_rule['trigger_level']}"
        ),
        linkage.SOURCE_QUALITY_ID: quality_id,
        linkage.SOURCE_QUALITY_CODE: water_quality_entry.get("登记编号", ""),
        linkage.SOURCE_RULE_ID: rule_id,
    }
    rows.append(event)
    linkage.register_alert_for_quality(water_quality_entry, event)
    return event


# ============================================================
# 排污溯源 - 排放超标判定
# ============================================================

def check_discharge_exceedance(
    discharge_entry: dict[str, Any],
    exceed_thresholds: dict[str, float] | None = None,
) -> bool:
    """判断排放记录是否超标。

    交叉模块流程：排放记录 → 督办整改
    """
    if exceed_thresholds is None:
        exceed_thresholds = {
            "排放总量": 100.0,
            "浓度均值": 50.0,
            "超标时长": 2.0,
        }
    exceed = False
    for field, threshold in exceed_thresholds.items():
        val = parse_numeric(discharge_entry.get(field))
        if val is not None and val > threshold:
            exceed = True
            break
    return exceed


def auto_create_rectify_order_from_discharge(
    discharge_entry: dict[str, Any],
) -> dict[str, Any] | None:
    """排放超标时自动发起督办整改。

    交叉模块流程：排放记录超标 → 督办整改
    """
    if not check_discharge_exceedance(discharge_entry):
        return None

    rows = _store().rows("rectify_order")
    order_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1

    order = {
        "id": order_id,
        "status": "草稿",
        "pending": True,
        "abnormal": True,
        "污染问题": f"排放超标：总量{discharge_entry.get('排放总量', 'N/A')}，"
                   f"浓度均值{discharge_entry.get('浓度均值', 'N/A')}",
        "责任单位": discharge_entry.get("责任单位", "待确认"),
        "整改期限": (datetime.now() + timedelta(days=15)).strftime("%Y-%m-%d"),
        "执法依据": "《水污染防治法》第十条",
        "登记编号": f"RECT-{order_id:04d}",
        "负责人": discharge_entry.get("负责人", ""),
        "生效版本": "v1",
        "备注说明": f"由排放记录{discharge_entry.get('id')}超标自动发起",
        "_source_discharge_id": discharge_entry.get("id"),
    }
    rows.append(order)
    return order


# ============================================================
# 巡河记录 → 排污溯源/执法案件
# ============================================================

def create_pollution_source_from_patrol(
    patrol_entry: dict[str, Any],
) -> dict[str, Any] | None:
    """巡河发现问题时新建排污溯源记录。

    交叉模块流程：巡河记录 → 排污溯源
    """
    finding = patrol_entry.get("发现问题", "")
    if not finding or "正常" in finding:
        return None

    rows = _store().rows("pollution_src")
    src_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1

    src = {
        "id": src_id,
        "status": "草稿",
        "pending": True,
        "abnormal": True,
        "污染源名称": f"巡河发现-{patrol_entry.get('巡查河段', '未知河段')}",
        "排放口位置": patrol_entry.get("巡查河段", "未知"),
        "主要污染物": finding[:20],
        "排放规律": "间歇性排放",
        "登记编号": f"POLL-{src_id:04d}",
        "负责人": patrol_entry.get("负责人", ""),
        "生效版本": "v1",
        "备注说明": f"由巡河记录{patrol_entry.get('id')}发现",
        "_source_patrol_id": patrol_entry.get("id"),
    }
    rows.append(src)
    return src


def create_justice_case_from_patrol(
    patrol_entry: dict[str, Any],
) -> dict[str, Any] | None:
    """巡河发现严重问题时新建执法案件。

    交叉模块流程：巡河记录 → 执法案件
    """
    finding = patrol_entry.get("发现问题", "")
    if not finding or "违法" not in finding and "严重" not in finding:
        return None

    rows = _store().rows("justice_case")
    case_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1

    case = {
        "id": case_id,
        "status": "草稿",
        "pending": True,
        "abnormal": True,
        "案由描述": f"巡河发现:{finding[:40]}",
        "当事人": patrol_entry.get("当事人", "待确认"),
        "处罚依据": "《水污染防治法》",
        "处罚金额": 10.0,
        "登记编号": f"JUST-{case_id:04d}",
        "负责人": patrol_entry.get("负责人", ""),
        "生效版本": "v1",
        "备注说明": f"由巡河记录{patrol_entry.get('id')}发现问题",
        "_source_patrol_id": patrol_entry.get("id"),
    }
    rows.append(case)
    return case


# ============================================================
# 督办整改 → 整改进展/生态修复
# ============================================================

def check_rectify_deadline(rectify_order: dict[str, Any]) -> dict[str, Any]:
    """检查督办单整改期限。

    规则：已确认的督办单，若过期未完成整改，标记为超期。
    """
    deadline_str = rectify_order.get("整改期限", "")
    try:
        deadline = datetime.strptime(deadline_str, "%Y-%m-%d")
    except (ValueError, TypeError):
        return {"overdue": False, "days_remaining": None}

    days_remaining = (deadline - datetime.now()).days
    return {
        "overdue": days_remaining < 0,
        "days_remaining": days_remaining,
        "deadline": deadline_str,
    }


def auto_create_eco_restore_from_rectify(
    rectify_order: dict[str, Any],
) -> dict[str, Any] | None:
    """督办单涉及生态破坏时，触发生态修复项目。

    交叉模块流程：督办整改 → 生态修复
    """
    problem = rectify_order.get("污染问题", "")
    eco_keywords = ["生态", "植被", "水体", "栖息地", "湿地", "藻华", "底泥"]
    if not any(kw in problem for kw in eco_keywords):
        return None

    rows = _store().rows("eco_restore")
    restore_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1

    restore = {
        "id": restore_id,
        "status": "草稿",
        "pending": True,
        "abnormal": False,
        "修复水域": rectify_order.get("污染问题", "")[:20],
        "修复方案": f"对应督办{rectify_order.get('id')}的生态修复方案",
        "植被恢复": "沉水+挺水植物复合群落",
        "投放物种": "鲢鳙鱼苗500尾",
        "登记编号": f"ECO_-{restore_id:04d}",
        "负责人": rectify_order.get("负责人", ""),
        "生效版本": "v1",
        "备注说明": f"由督办单{rectify_order.get('id')}自动发起",
        "_source_rectify_id": rectify_order.get("id"),
    }
    rows.append(restore)
    return restore


# ============================================================
# 生态修复 → 修复验收
# ============================================================

def auto_create_restore_check(
    eco_restore_entry: dict[str, Any],
) -> dict[str, Any] | None:
    """生态修复项目完成后生成验收报告。

    交叉模块流程：生态修复 → 修复验收
    """
    if eco_restore_entry.get("status") != "已确认":
        return None

    rows = _store().rows("restore_check")
    check_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1

    check = {
        "id": check_id,
        "status": "草稿",
        "pending": True,
        "abnormal": False,
        "验收日期": datetime.now().strftime("%Y-%m-%d"),
        "水质复测": "待检测",
        "植被覆盖率": "0%",
        "生态评分": "0",
        "登记编号": f"REST-{check_id:04d}",
        "负责人": eco_restore_entry.get("负责人", ""),
        "生效版本": "v1",
        "备注说明": f"由修复项目{eco_restore_entry.get('id')}发起验收",
        "_source_eco_restore_id": eco_restore_entry.get("id"),
        "_restore_water": eco_restore_entry.get("修复水域", ""),
    }
    rows.append(check)
    return check


# ============================================================
# 修复验收 → 水质复测关联
# ============================================================

def link_restore_check_to_water_quality(
    restore_check_entry: dict[str, Any],
) -> dict[str, Any] | None:
    """为修复验收创建关联的水质复测记录。

    交叉模块流程：修复验收 → 水质检测
    """
    water_name = restore_check_entry.get("_restore_water", "") or \
        restore_check_entry.get("备注说明", "")
    rows = _store().rows("water_quality")
    wq_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1

    wq = {
        "id": wq_id,
        "status": "草稿",
        "pending": True,
        "abnormal": False,
        "采样日期": datetime.now().strftime("%Y-%m-%d"),
        "pH值": "0",
        "溶解氧": "0",
        "氨氮浓度": "0",
        "所属水域": water_name,
        "登记编号": f"WATE-{wq_id:04d}",
        "负责人": restore_check_entry.get("负责人", ""),
        "生效版本": "v1",
        "备注说明": f"修复验收{restore_check_entry.get('id')}关联的水质复测",
        "_source_restore_check_id": restore_check_entry.get("id"),
    }
    rows.append(wq)
    return wq


# ============================================================
# 监测站点 → 水质检测关联
# ============================================================

def get_station_context_for_water_quality(
    station_name: str,
) -> dict[str, Any] | None:
    """根据监测站点名称获取设备信息，供水质检测参考。

    交叉模块流程：监测站点 → 水质检测
    """
    for station in _store().rows("monitor_stn"):
        if station.get("站点名称") == station_name:
            return {
                "station_id": station.get("id"),
                "device_model": station.get("设备型号", ""),
                "install_date": station.get("安装日期", ""),
                "maintenance_cycle": station.get("运维周期", ""),
            }
    return None


def check_station_maintenance_overdue() -> list[dict[str, Any]]:
    """检查监测站点运维是否超期。

    规则：安装日期距今超过运维周期天数则视为需维护。
    """
    overdue_stations = []
    for station in _store().rows("monitor_stn"):
        install_date_str = station.get("安装日期", "")
        cycle_str = station.get("运维周期", "")
        try:
            install_date = datetime.strptime(install_date_str, "%Y-%m-%d")
            cycle_days = parse_numeric(cycle_str) or 90
        except (ValueError, TypeError):
            continue

        elapsed = (datetime.now() - install_date).days
        next_maintenance = timedelta(days=cycle_days)
        if elapsed > cycle_days:
            overdue_stations.append({
                "station_id": station.get("id"),
                "station_name": station.get("站点名称", ""),
                "install_date": install_date_str,
                "cycle_days": cycle_days,
                "days_overdue": elapsed - cycle_days,
            })
    return overdue_stations


# ============================================================
# 藻华防控 → 水质检测趋势
# ============================================================

def get_algae_trend_for_water_body(water_name: str) -> dict[str, Any]:
    """查询指定水域的藻华防控趋势，供水质检测分析。

    交叉模块流程：藻华防控 → 水质检测
    """
    algae_records = [
        r for r in _store().rows("algae_ctrl")
        if r.get("爆发水域") == water_name
    ]

    if not algae_records:
        return {"water_name": water_name, "record_count": 0, "latest_density": None}

    latest = max(algae_records, key=lambda r: r.get("id", 0))
    densities = [parse_numeric(r.get("藻类密度", 0)) or 0 for r in algae_records]
    total_salvage = sum(parse_numeric(r.get("打捞数量", 0)) or 0 for r in algae_records)

    return {
        "water_name": water_name,
        "record_count": len(algae_records),
        "latest_density": parse_numeric(latest.get("藻类密度")),
        "latest_level": latest.get("预警级别", ""),
        "avg_density": sum(densities) / len(densities) if densities else 0,
        "trend": "上升" if len(densities) >= 2 and densities[-1] > densities[-2] else "下降",
        "total_salvage": total_salvage,
    }


# ============================================================
# 底泥治理 → 生态修复
# ============================================================

def link_sediment_to_eco_restore(
    sediment_entry: dict[str, Any],
) -> dict[str, Any] | None:
    """底泥治理项目关联生态修复计划。

    交叉模块流程：底泥治理 → 生态修复
    """
    if sediment_entry.get("status") != "已确认":
        return None

    rows = _store().rows("eco_restore")
    restore_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1

    segment = sediment_entry.get("清淤河段", "")
    thickness = sediment_entry.get("淤泥厚度", "")

    restore = {
        "id": restore_id,
        "status": "草稿",
        "pending": True,
        "abnormal": False,
        "修复水域": segment,
        "修复方案": f"底泥清淤后生态恢复：{segment}，清淤厚度{thickness}",
        "植被恢复": "河岸带植被重建",
        "投放物种": "本地鱼类种群恢复",
        "登记编号": f"ECO_-{restore_id:04d}",
        "负责人": sediment_entry.get("负责人", ""),
        "生效版本": "v1",
        "备注说明": f"由底泥治理项目{sediment_entry.get('id')}关联发起",
        "_source_sediment_id": sediment_entry.get("id"),
    }
    rows.append(restore)
    return restore


# ============================================================
# 公众举报 → 督办整改
# ============================================================

def auto_create_rectify_from_public_report(
    public_report_entry: dict[str, Any],
) -> dict[str, Any] | None:
    """公众举报受理后自动发起督办整改。

    交叉模块流程：公众举报 → 督办整改
    """
    if public_report_entry.get("status") != "已确认":
        return None

    rows = _store().rows("rectify_order")
    order_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1

    report_content = public_report_entry.get("举报内容", "")
    conclusion = public_report_entry.get("处理结论", "")

    order = {
        "id": order_id,
        "status": "草稿",
        "pending": True,
        "abnormal": True,
        "污染问题": f"公众举报:{report_content[:30]}",
        "责任单位": conclusion[:20] if conclusion else "待确认",
        "整改期限": (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d"),
        "执法依据": "《环境保护法》",
        "登记编号": f"RECT-{order_id:04d}",
        "负责人": public_report_entry.get("负责人", ""),
        "生效版本": "v1",
        "备注说明": f"由公众举报{public_report_entry.get('id')}受理后发起",
        "_source_report_id": public_report_entry.get("id"),
    }
    rows.append(order)
    return order


# ============================================================
# 水体登记 → 采样布点 → 水质检测 关联
# ============================================================

def create_sample_point_for_water_body(
    water_body_entry: dict[str, Any],
) -> dict[str, Any] | None:
    """为已确认水体自动创建采样点。

    交叉模块流程：水体登记 → 采样布点
    """
    if water_body_entry.get("status") != "已确认":
        return None

    rows = _store().rows("sample_point")
    sp_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1

    water_name = water_body_entry.get("水域名称", "")
    basin = water_body_entry.get("所属流域", "")

    sp = {
        "id": sp_id,
        "status": "草稿",
        "pending": True,
        "abnormal": False,
        "点位坐标": f"{basin}-{sp_id:02d}",
        "采样深度": "表层0.5m",
        "监测指标": "pH值、溶解氧、氨氮浓度",
        "采样频次": "每周一次",
        "登记编号": f"SAMP-{sp_id:04d}",
        "负责人": water_body_entry.get("负责人", ""),
        "生效版本": "v1",
        "备注说明": f"由水体登记{water_body_entry.get('id')}自动创建采样点",
        "_source_water_body_id": water_body_entry.get("id"),
        "_water_name": water_name,
    }
    rows.append(sp)
    return sp


# ============================================================
# 行政区划/流域统计
# ============================================================

def basin_summary() -> list[dict[str, Any]]:
    """按流域汇总水体与污染数据。"""
    basins: dict[str, dict[str, Any]] = {}
    for wb in _store().rows("water_body"):
        basin = wb.get("所属流域", "未知流域")
        if basin not in basins:
            basins[basin] = {"basin": basin, "water_count": 0, "abnormal_count": 0}
        basins[basin]["water_count"] += 1
        if wb.get("abnormal"):
            basins[basin]["abnormal_count"] += 1
    return list(basins.values())


def cross_module_dashboard() -> dict[str, Any]:
    """生成跨模块仪表板数据。"""
    return {
        "cross_flows_configured": 10,
        "flows": [
            "water_body → sample_point → water_quality",
            "alert_rule × water_quality → alert_event",
            "alert_event → pollution_src → discharge_rec",
            "discharge_rec → rectify_order → rectify_prog",
            "rectify_order → eco_restore → restore_check",
            "river_patrol → pollution_src | justice_case",
            "algae_ctrl → water_quality",
            "monitor_stn → water_quality",
            "sediment → eco_restore",
            "public_report → rectify_order",
        ],
        "personas": {
            "环保专员": sorted(modules_for_persona("环保专员")),
            "检测员": sorted(modules_for_persona("检测员")),
            "治理队长": sorted(modules_for_persona("治理队长")),
        },
        "basin_summary": basin_summary(),
        "total_modules": len(_store().module_names()),
    }