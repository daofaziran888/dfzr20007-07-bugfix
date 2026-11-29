"""业务API路由：跨模块流程、预警检测、超标判定等核心业务接口。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query

from app.business_engine import (
    auto_create_alert_event,
    auto_create_eco_restore_from_rectify,
    auto_create_rectify_from_public_report,
    auto_create_rectify_order_from_discharge,
    auto_create_restore_check,
    check_discharge_exceedance,
    check_rectify_deadline,
    check_station_maintenance_overdue,
    check_water_quality_threshold,
    create_justice_case_from_patrol,
    create_pollution_source_from_patrol,
    create_sample_point_for_water_body,
    cross_module_dashboard,
    get_algae_trend_for_water_body,
    get_station_context_for_water_quality,
    link_restore_check_to_water_quality,
    link_sediment_to_eco_restore,
    modules_for_persona,
    persona_for_module,
)
from app.store import store

router = APIRouter(prefix="/api/biz", tags=["业务引擎"])

# ============================================================
# 仪表板
# ============================================================


@router.get("/dashboard")
def biz_dashboard() -> dict[str, Any]:
    """跨模块业务数据仪表板。"""
    return cross_module_dashboard()


# ============================================================
# 角色操作准入
# ============================================================


@router.get("/persona/{module_key}")
def module_persona(module_key: str) -> dict[str, Any]:
    """查询模块所属角色。"""
    persona = persona_for_module(module_key)
    if persona is None:
        raise HTTPException(status_code=404, detail=f"未找到模块{module_key}的角色归属")
    return {"module": module_key, "persona": persona, "modules": sorted(modules_for_persona(persona))}


# ============================================================
# 流程1：水质检测 → 预警规则交叉校验
# ============================================================


@router.post("/check-quality-threshold/{quality_ref}")
def check_quality_threshold(quality_ref: str) -> dict[str, Any]:
    """对指定水质检测记录运行全部预警规则，返回触发情况。

    交叉模块：水质检测 × 预警规则 → 预警事件
    支持数字 id 或登记编号；生成的预警写入实际来源，同一检测同一规则只生成一次。
    """
    from app.services.linkage import resolve_entry

    quality_entry = resolve_entry("water_quality", quality_ref)
    if quality_entry is None:
        raise HTTPException(status_code=404, detail=f"水质检测记录{quality_ref}不存在")

    alert_rules = store.rows("alert_rule")
    triggered = check_water_quality_threshold(quality_entry, alert_rules)

    events_created = []
    for rule in triggered:
        event = auto_create_alert_event(quality_entry, rule)
        events_created.append(event)

    return {
        "quality_id": quality_entry.get("id"),
        "quality_registration": quality_entry.get("登记编号", ""),
        "rules_checked": len(alert_rules),
        "triggered_count": len(triggered),
        "triggered_rules": triggered,
        "events_created": events_created,
        "associated_alert_ids": [event.get("id") for event in events_created],
    }


@router.get("/quality/{quality_ref}/confirmation")
def quality_confirmation(quality_ref: str, request_id: str | None = None) -> dict[str, Any]:
    """核对一笔结果未知的原确认：已生效返回回执，未生效可重新办理。"""
    from app.services import service_for

    service = service_for("water_quality")
    entry = service.resolve(quality_ref)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"水质检测记录{quality_ref}不存在")
    return service.confirmation_status(int(entry["id"]), request_id)


@router.get("/quality/{quality_ref}/review")
def quality_review(quality_ref: str) -> dict[str, Any]:
    """查看本次检测的异常复核轮次与各指标完成情况。"""
    from app.services import service_for

    service = service_for("water_quality")
    entry = service.resolve(quality_ref)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"水质检测记录{quality_ref}不存在")
    return service.review_status(int(entry["id"]))


@router.get("/quality/{quality_ref}/alerts")
def quality_alerts(quality_ref: str) -> dict[str, Any]:
    """按实际关联列出某次检测生成的全部预警事件。"""
    from app.services import service_for

    service = service_for("water_quality")
    entry = service.resolve(quality_ref)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"水质检测记录{quality_ref}不存在")
    alerts = service.linked_alerts(int(entry["id"])) or []
    return {
        "quality_id": entry["id"],
        "registration": entry.get("登记编号", ""),
        "alerts": alerts,
        "total": len(alerts),
    }


@router.get("/alerts/{alert_ref}/association")
def alert_association(alert_ref: str) -> dict[str, Any]:
    """查看预警事件与检测的实际关联（两个模块 id 相同不算关联）。"""
    from app.services import service_for
    from app.services.linkage import resolve_entry

    service = service_for("alert_event")
    entry = resolve_entry("alert_event", alert_ref)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"预警事件{alert_ref}不存在")
    return service.association(int(entry["id"])) or {}


@router.get("/quality/{quality_ref}/issuance-receipt")
def quality_issuance_receipt(quality_ref: str) -> dict[str, Any]:
    """取回某次检测这一轮已经签发的预警办理回执。"""
    from app.services import service_for
    from app.services.linkage import issuance_by_quality

    service = service_for("water_quality")
    entry = service.resolve(quality_ref)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"水质检测记录{quality_ref}不存在")
    receipt = issuance_by_quality(int(entry["id"]))
    if receipt is None:
        return {"quality_id": entry["id"], "receipt": None, "message": "该检测尚无可取回的预警办理回执"}
    return {"quality_id": entry["id"], "receipt": receipt}


@router.post("/system/original-confirm-service")
def set_original_confirm_service(
    online: bool | None = Query(default=None),
    body: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    """模拟原确认服务上线/离线，用于现场原件核验与离线提交。

    支持 `?online=false` 查询参数，也接受 `{"online": false}` 请求体。
    """
    from app.services.linkage import set_original_service_online

    if online is None:
        online = True
        if isinstance(body, dict) and "online" in body:
            online = bool(body["online"])
    return {"original_confirm_online": set_original_service_online(online)}


@router.get("/system/original-confirm-service")
def get_original_confirm_service() -> dict[str, Any]:
    from app.services.linkage import original_service_online

    return {"original_confirm_online": original_service_online()}


# ============================================================
# 流程2：排放记录 → 超标判定 → 督办整改
# ============================================================


@router.post("/check-discharge-exceed/{discharge_id}")
def check_discharge_exceed(discharge_id: int) -> dict[str, Any]:
    """检测排放记录是否超标，超标则自动发起督办。

    交叉模块：排放记录 → 督办整改
    """
    discharge_entry = store.find("discharge_rec", discharge_id)
    if discharge_entry is None:
        raise HTTPException(status_code=404, detail=f"排放记录{discharge_id}不存在")

    exceeded = check_discharge_exceedance(discharge_entry)
    result = {
        "discharge_id": discharge_id,
        "exceeded": exceeded,
    }

    if exceeded:
        order = auto_create_rectify_order_from_discharge(discharge_entry)
        result["rectify_order_created"] = order

    return result


# ============================================================
# 流程3：巡河记录 → 排污溯源 / 执法案件
# ============================================================


@router.post("/process-patrol-finding/{patrol_id}")
def process_patrol_finding(patrol_id: int) -> dict[str, Any]:
    """处理巡河记录发现的问题，可能创建排污溯源或执法案件。

    交叉模块：巡河记录 → 排污溯源 | 执法案件
    """
    patrol_entry = store.find("river_patrol", patrol_id)
    if patrol_entry is None:
        raise HTTPException(status_code=404, detail=f"巡河记录{patrol_id}不存在")

    result = {"patrol_id": patrol_id, "finding": patrol_entry.get("发现问题", "")}

    # 创建排污溯源
    src = create_pollution_source_from_patrol(patrol_entry)
    if src:
        result["pollution_src_created"] = src

    # 创建执法案件
    case = create_justice_case_from_patrol(patrol_entry)
    if case:
        result["justice_case_created"] = case

    if not result.get("pollution_src_created") and not result.get("justice_case_created"):
        result["action"] = "no_action_needed"
        result["message"] = "巡河发现问题不严重，无需创建污染源或执法案件"

    return result


# ============================================================
# 流程4：督办整改 → 生态修复
# ============================================================


@router.post("/trigger-eco-restore/{rectify_id}")
def trigger_eco_restore(rectify_id: int) -> dict[str, Any]:
    """根据督办单内容判断是否需要生态修复，自动创建修复项目。

    交叉模块：督办整改 → 生态修复
    """
    rectify_entry = store.find("rectify_order", rectify_id)
    if rectify_entry is None:
        raise HTTPException(status_code=404, detail=f"督办单{rectify_id}不存在")

    deadline_info = check_rectify_deadline(rectify_entry)
    result = {
        "rectify_id": rectify_id,
        "deadline": deadline_info,
    }

    restore = auto_create_eco_restore_from_rectify(rectify_entry)
    if restore:
        result["eco_restore_created"] = restore
    else:
        result["eco_restore_created"] = None
        result["message"] = "督办内容不涉及生态问题，无需创建生态修复项目"

    return result


# ============================================================
# 流程5：生态修复 → 修复验收
# ============================================================


@router.post("/trigger-restore-check/{restore_id}")
def trigger_restore_check(restore_id: int) -> dict[str, Any]:
    """生态修复完成后自动创建验收报告及水质复测。

    交叉模块：生态修复 → 修复验收 → 水质复测
    """
    restore_entry = store.find("eco_restore", restore_id)
    if restore_entry is None:
        raise HTTPException(status_code=404, detail=f"修复项目{restore_id}不存在")

    result = {"restore_id": restore_id}

    check = auto_create_restore_check(restore_entry)
    if check:
        result["restore_check_created"] = check
        # 关联水质复测
        wq = link_restore_check_to_water_quality(check)
        if wq:
            result["water_quality_retest_created"] = wq
    else:
        result["message"] = "修复项目未完成，暂不生成验收"

    return result


# ============================================================
# 流程6：水体登记 → 采样布点 → 水质检测
# ============================================================


@router.post("/create-sample-point/{water_body_id}")
def create_sample_point(water_body_id: int) -> dict[str, Any]:
    """为已确认水体自动创建采样点。

    交叉模块：水体登记 → 采样布点
    """
    wb_entry = store.find("water_body", water_body_id)
    if wb_entry is None:
        raise HTTPException(status_code=404, detail=f"水体{water_body_id}不存在")

    sp = create_sample_point_for_water_body(wb_entry)
    if sp:
        return {"water_body_id": water_body_id, "sample_point_created": sp}
    else:
        return {
            "water_body_id": water_body_id,
            "sample_point_created": None,
            "message": "水体状态未确认，无法创建采样点",
        }


# ============================================================
# 流程7：监测站点 → 水质检测关联
# ============================================================


@router.get("/station-context/{station_name}")
def station_context(station_name: str) -> dict[str, Any]:
    """查询监测站点信息，供水质检测参考。

    交叉模块：监测站点 → 水质检测
    """
    context = get_station_context_for_water_quality(station_name)
    if context is None:
        raise HTTPException(status_code=404, detail=f"监测站点{station_name}不存在")
    return context


@router.get("/station-maintenance-overdue")
def station_maintenance_overdue() -> dict[str, Any]:
    """检查监测站点运维超期情况。"""
    overdue = check_station_maintenance_overdue()
    return {"overdue_stations": overdue, "total_overdue": len(overdue)}


# ============================================================
# 流程8：藻华防控 → 水质趋势
# ============================================================


@router.get("/algae-trend/{water_name}")
def algae_trend(water_name: str) -> dict[str, Any]:
    """获取指定水域的藻华防控趋势。

    交叉模块：藻华防控 → 水质检测
    """
    return get_algae_trend_for_water_body(water_name)


# ============================================================
# 流程9：底泥治理 → 生态修复
# ============================================================


@router.post("/link-sediment-restore/{sediment_id}")
def link_sediment_restore(sediment_id: int) -> dict[str, Any]:
    """底泥治理项目关联生态修复计划。

    交叉模块：底泥治理 → 生态修复
    """
    sediment_entry = store.find("sediment", sediment_id)
    if sediment_entry is None:
        raise HTTPException(status_code=404, detail=f"底泥治理项目{sediment_id}不存在")

    restore = link_sediment_to_eco_restore(sediment_entry)
    if restore:
        return {"sediment_id": sediment_id, "eco_restore_created": restore}
    else:
        return {
            "sediment_id": sediment_id,
            "eco_restore_created": None,
            "message": "底泥治理项目未确认，无法关联生态修复",
        }


# ============================================================
# 流程10：公众举报 → 督办整改
# ============================================================


@router.post("/process-public-report/{report_id}")
def process_public_report(report_id: int) -> dict[str, Any]:
    """公众举报受理后自动发起督办整改。

    交叉模块：公众举报 → 督办整改
    """
    report_entry = store.find("public_report", report_id)
    if report_entry is None:
        raise HTTPException(status_code=404, detail=f"举报记录{report_id}不存在")

    result = {"report_id": report_id}
    order = auto_create_rectify_from_public_report(report_entry)
    if order:
        result["rectify_order_created"] = order
    else:
        result["rectify_order_created"] = None
        result["message"] = "举报尚未受理，无法发起督办"

    return result


# ============================================================
# 督办整改期限检查
# ============================================================


@router.get("/check-rectify-deadline/{rectify_id}")
def check_rectify_deadline_api(rectify_id: int) -> dict[str, Any]:
    """检查指定督办单的整改期限。"""
    rectify_entry = store.find("rectify_order", rectify_id)
    if rectify_entry is None:
        raise HTTPException(status_code=404, detail=f"督办单{rectify_id}不存在")
    return {
        "rectify_id": rectify_id,
        "problem": rectify_entry.get("污染问题", ""),
        **check_rectify_deadline(rectify_entry),
    }