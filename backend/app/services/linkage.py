"""跨模块业务关联与办理回执。

这里集中处理三件容易互相污染的事情：

1. 水质检测与预警事件之间的“实际关联”。两个模块的 id 恰好相同不构成关联，
   只有生成预警时写入的来源字段才算数。
2. 同一笔业务的办理回执。回执按请求号和业务对象双重登记，跨页面、断线重试
   都取回同一张回执，保证一笔业务至多生效一次。
3. 现场仪器签发的检测原件。原件用「站号 + 原件编号」标识，实验室和站点
   各持一份副本；邻站同编号的样本不是本检测的原件。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.store import store

# 实际关联字段。生成预警时写入，读取时只认这几个字段。
SOURCE_QUALITY_ID = "_source_water_quality_id"
SOURCE_QUALITY_CODE = "_source_quality_code"
SOURCE_RULE_ID = "_source_alert_rule_id"

REG_ACTION_RECEIPTS = "action_receipts"
REG_REQUEST_KEYS = "request_keys"
REG_ORIGINAL_WRITEOFFS = "original_writeoffs"
REG_ORIGINAL_BINDINGS = "original_bindings"
REG_REVIEW_ROUNDS = "review_rounds"
REG_SYSTEM = "system"

DEFAULT_ORIGINAL_SERVICE = {"original_confirm_online": True}


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def system_state() -> dict[str, Any]:
    state = store.registry(REG_SYSTEM)
    for key, value in DEFAULT_ORIGINAL_SERVICE.items():
        state.setdefault(key, value)
    return state


def original_service_online() -> bool:
    return bool(system_state().get("original_confirm_online", True))


def set_original_service_online(online: bool) -> bool:
    system_state()["original_confirm_online"] = bool(online)
    return original_service_online()


def linked_quality_id(alert_entry: dict[str, Any]) -> int | None:
    """返回预警事件实际关联的水质检测 id；没有关联时返回 None。

    绝不能用“预警 id == 检测 id”来猜关联。
    """
    raw = alert_entry.get(SOURCE_QUALITY_ID)
    if raw in (None, ""):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def linked_quality(alert_entry: dict[str, Any]) -> dict[str, Any] | None:
    quality_id = linked_quality_id(alert_entry)
    if quality_id is None:
        return None
    return store.find("water_quality", quality_id)


def alerts_for_quality(quality_id: int) -> list[dict[str, Any]]:
    """按实际关联查找某次检测产生的全部预警事件。"""
    return [
        row for row in store.rows("alert_event")
        if linked_quality_id(row) == int(quality_id)
    ]


def resolve_entry(module: str, reference: Any) -> dict[str, Any] | None:
    """按数字 id 或登记编号查找记录。"""
    text = str(reference or "").strip()
    if not text:
        return None
    try:
        entry = store.find(module, int(text))
    except (TypeError, ValueError):
        entry = None
    if entry is not None:
        return entry
    for row in store.rows(module):
        if str(row.get("登记编号", "")).casefold() == text.casefold():
            return row
    return None


# ============================================================
# 办理回执
# ============================================================

def make_receipt(
    *,
    module: str,
    entry: dict[str, Any],
    action: str,
    status: str,
    prefix: str,
    request_key: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    entry_id = int(entry.get("id", 0))
    receipt = {
        "receipt_no": f"{prefix}-{entry_id:04d}",
        "module": module,
        "entry_id": entry_id,
        "registration": entry.get("登记编号", ""),
        "action": action,
        "status": status,
        "request_id": request_key,
        "issued_at": now_text(),
    }
    receipt.update(extra or {})
    return receipt


def find_receipt(module: str, entry_id: int, action: str, request_key: str | None) -> dict[str, Any] | None:
    """按业务对象或请求号取回此前已经开具的回执。"""
    receipts = store.registry(REG_ACTION_RECEIPTS)
    if request_key:
        record = receipts.get(f"key:{module}:{entry_id}:{action}:{request_key}")
        if record is not None:
            return record
    return receipts.get(f"entry:{module}:{entry_id}:{action}")


def remember_receipt(
    module: str,
    entry_id: int,
    action: str,
    request_key: str | None,
    receipt: dict[str, Any],
) -> None:
    receipts = store.registry(REG_ACTION_RECEIPTS)
    receipts[f"entry:{module}:{entry_id}:{action}"] = receipt
    if request_key:
        receipts[f"key:{module}:{entry_id}:{action}:{request_key}"] = receipt


def request_key_conflict(module: str, entry_id: int, action: str, request_key: str | None) -> str | None:
    """同一个请求号不能落到两笔不同的业务上。"""
    if not request_key:
        return None
    keys = store.registry(REG_REQUEST_KEYS)
    record = keys.get(request_key)
    target = (module, int(entry_id), action)
    if record is not None and tuple(record) != target:
        return "请求号已用于另一笔业务，请为本笔业务使用新的请求号"
    keys[request_key] = list(target)
    return None


# ============================================================
# 现场仪器签发的检测原件
# ============================================================

def original_identity(station_no: Any, original_no: Any) -> str:
    return f"{str(station_no or '').strip()}|{str(original_no or '').strip()}"


def original_for_quality(quality: dict[str, Any]) -> dict[str, Any] | None:
    value = quality.get("_signed_original")
    return value if isinstance(value, dict) else None


def validate_original(quality: dict[str, Any], fields: dict[str, Any]) -> tuple[bool, str]:
    """校验提交的原件是否就是本次检测签发的那一份（无副作用）。

    只认记录里已签发的原件，不会因为提交方自带站号/编号就临时补一份出来。
    """
    station_no = str(fields.get("station_no", "")).strip()
    original_no = str(fields.get("original_no", "")).strip()
    if not original_no:
        return False, "未提供原件编号"
    if not station_no:
        return False, "原件缺少站号，无法确认是否属于本次检测"

    original = original_for_quality(quality)
    if original is None:
        return False, "本次检测没有签发记录，无法核对原件"

    if str(original.get("station_no", "")).strip() != station_no:
        return False, "原件站号与本次检测的签发站号不一致"
    if str(original.get("original_no", "")).strip() != original_no:
        return False, "原件编号与本次检测的签发原件不一致"

    # 同一份原件只能绑定一笔检测，防止邻站拿同编号样本冒用。
    bindings = store.registry(REG_ORIGINAL_BINDINGS)
    identity = original_identity(station_no, original_no)
    bound = bindings.get(identity)
    if bound is not None and int(bound) != int(quality.get("id", 0)):
        return False, "该原件已绑定到另一笔检测，不能重复使用"

    signature = str(fields.get("signature", "") or "").strip()
    expected = str(original.get("signature", "") or "").strip()
    if expected and signature and signature != expected:
        return False, "原件签名与签发记录不一致"
    if expected and not signature:
        return False, "原件缺少签名"

    return True, "原件校验通过"


def bind_original(quality: dict[str, Any], fields: dict[str, Any]) -> None:
    """签发通过后，把原件与本次检测绑定，防止跨检测重复使用。"""
    identity = original_identity(fields.get("station_no"), fields.get("original_no"))
    store.registry(REG_ORIGINAL_BINDINGS)[identity] = int(quality.get("id", 0))


def write_off_original(
    quality: dict[str, Any],
    original_fields: dict[str, Any],
    *,
    copy_name: str,
    by: str,
    role: str,
) -> dict[str, Any]:
    """核销原件的一份副本，返回可放进回执的核销记录。"""
    original = original_for_quality(quality) or {}
    copies = original.get("copies")
    if not isinstance(copies, dict):
        copies = {"实验室": "在库", "站点": "在库"}
        original["copies"] = copies
    # 提交方出示的是哪一份就核销哪一份；没有该副本时退回到另一份。
    if copies.get(copy_name) != "已核销" and copy_name in copies:
        target = copy_name
    else:
        target = next(
            (name for name, state in copies.items() if state != "已核销"),
            copy_name,
        )
    if target in copies:
        copies[target] = "已核销"

    record = {
        "station_no": original_fields.get("station_no", original.get("station_no", "")),
        "original_no": original_fields.get("original_no", original.get("original_no", "")),
        "copy": target,
        "by": by,
        "role": role,
        "at": now_text(),
    }
    writeoffs = original.setdefault("writeoffs", [])
    writeoffs.append(record)
    original["status"] = (
        "已核销" if all(state == "已核销" for state in copies.values()) else "部分核销"
    )
    store.registry(REG_ORIGINAL_WRITEOFFS)[
        original_identity(record["station_no"], record["original_no"])
    ] = record
    return record


# ============================================================
# 关联资格
# ============================================================

def confirmation_receipt(quality: dict[str, Any]) -> dict[str, Any] | None:
    value = quality.get("_confirmation_receipt")
    return value if isinstance(value, dict) else None


def confirmation_effective(quality: dict[str, Any]) -> bool:
    """检测确认是否已经生效。

    以确认回执或已确认状态为准；草稿/待确认/已撤回都视为尚未生效。
    """
    if confirmation_receipt(quality) is not None:
        return True
    return quality.get("status") == "已确认"


def qualification_for(quality: dict[str, Any], basis: str) -> dict[str, Any]:
    receipt = confirmation_receipt(quality) or {}
    return {
        "quality_id": int(quality.get("id", 0)),
        "registration": quality.get("登记编号", ""),
        "status": quality.get("status", ""),
        "confirmed": confirmation_effective(quality),
        "basis": basis,
        "confirmation_receipt_no": receipt.get("receipt_no"),
        "sampled_at": quality.get("采样日期", ""),
    }


# ============================================================
# 异常复核轮次
# ============================================================

def review_round(quality_id: int) -> dict[str, Any]:
    """读取（必要时初始化）某次检测的异常复核轮次。"""
    rounds = store.registry(REG_REVIEW_ROUNDS)
    round_info = rounds.get(str(int(quality_id)))
    if round_info is None:
        quality = store.find("water_quality", int(quality_id))
        linked = alerts_for_quality(int(quality_id))
        confirmed = bool(quality) and confirmation_effective(quality)
        round_info = {
            "quality_id": int(quality_id),
            "round": 1,
            "state": "进行中" if linked else ("待复核" if confirmed else "未开始"),
            "linked_alert_ids": [row.get("id") for row in linked],
            "reviewed_indicators": {},
            "outstanding": _outstanding_indicators(linked),
            "started_at": now_text() if linked else None,
            "closed_at": None,
            "closed_by_alert_id": None,
            "closed_by_receipt": None,
        }
        rounds[str(int(quality_id))] = round_info
    return round_info


def _outstanding_indicators(alerts: list[dict[str, Any]]) -> list[str]:
    """尚未签发（复核完成）的指标。"""
    seen: list[str] = []
    for alert in alerts:
        if alert.get("status") != "已确认":
            indicator = str(alert.get("超标指标", ""))
            if indicator and indicator not in seen:
                seen.append(indicator)
    return seen


def register_alert_for_quality(quality: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    """把新生成的预警事件登记到检测的异常复核轮次里。"""
    round_info = review_round(int(quality.get("id", 0)))
    ids = round_info.setdefault("linked_alert_ids", [])
    if event.get("id") not in ids:
        ids.append(event.get("id"))
    round_info["state"] = "进行中"
    round_info["started_at"] = round_info.get("started_at") or now_text()
    round_info["outstanding"] = _outstanding_indicators(
        alerts_for_quality(int(quality.get("id", 0))))
    return round_info


def complete_indicator_review(
    quality_id: int,
    alert_entry: dict[str, Any],
    receipt: dict[str, Any],
) -> dict[str, Any]:
    """把某个指标的复核标记为完成，并在全部指标签发后结束本轮。"""
    round_info = review_round(int(quality_id))
    indicator = str(alert_entry.get("超标指标", ""))
    reviewed = round_info.setdefault("reviewed_indicators", {})
    if indicator:
        reviewed[indicator] = {
            "alert_id": alert_entry.get("id"),
            "receipt_no": receipt.get("receipt_no"),
            "at": now_text(),
        }
    round_info["outstanding"] = _outstanding_indicators(alerts_for_quality(int(quality_id)))
    if not round_info["outstanding"]:
        round_info["state"] = "已完成"
        round_info["closed_at"] = now_text()
        round_info["closed_by_alert_id"] = alert_entry.get("id")
        round_info["closed_by_receipt"] = receipt.get("receipt_no")
    return round_info


# ============================================================
# 预警签发
# ============================================================

def issuance_receipt_for(alert_entry: dict[str, Any]) -> dict[str, Any] | None:
    value = alert_entry.get("_issuance_receipt")
    return value if isinstance(value, dict) else None


def issuance_by_quality(quality_id: int) -> dict[str, Any] | None:
    """取回某次检测这一轮已经签发的预警办理回执。"""
    for alert_entry in alerts_for_quality(quality_id):
        receipt = issuance_receipt_for(alert_entry)
        if receipt is not None:
            return receipt
    return None


def pending_reason_for(alert_entry: dict[str, Any]) -> dict[str, Any] | None:
    value = alert_entry.get("_pending")
    return value if isinstance(value, dict) else None


def remember_pending(
    alert_entry: dict[str, Any],
    reason: str,
    *,
    alert_id: int,
    code: str = "confirmation_pending",
) -> dict[str, Any]:
    record = {
        "reason": reason,
        "code": code,
        "alert_id": alert_id,
        "at": now_text(),
        "resolved": False,
    }
    alert_entry["_pending"] = record
    return record


def visible_pending(alert_entry: dict[str, Any], quality: dict[str, Any] | None) -> dict[str, Any] | None:
    """返回当前应当展示的待办原因。

    检测确认后来补齐生效时，之前那条“确认未生效”的旧原因不再展示，
    避免预警事件一直挂着过时的水质错误。
    """
    record = pending_reason_for(alert_entry)
    if record is None or record.get("resolved"):
        return None
    if (
        record.get("code") == "confirmation_pending"
        and quality is not None
        and confirmation_effective(quality)
    ):
        return None
    return record


def resolve_pending(alert_entry: dict[str, Any]) -> None:
    record = pending_reason_for(alert_entry)
    if record is not None:
        record["resolved"] = True
        record["resolved_at"] = now_text()
    alert_entry.pop("_pending", None)

