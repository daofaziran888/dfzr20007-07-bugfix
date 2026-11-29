"""水质检测领域服务。

在水质检测里，「记录检测」不仅把记录推进到已确认，还会开具一张检测确认回执。
检测端发出请求后立刻断线时，服务端可能已经生效、也可能从未收到；回执按
请求号登记，回到水质检测可以核对结果未知的原确认，未生效时允许重新办理，
已生效时重试取回同一张回执，保证同一笔确认至多生效一次。
"""
from __future__ import annotations

from typing import Any

from app.services import linkage
from app.services.base import BaseModuleService
from app.store import store


class WaterQualityService(BaseModuleService):
    MODULE = "water_quality"
    ENTITY = "检测记录"
    RECEIPT_PREFIX = "WQCF"
    OPERATION_TERM = "记录检测"
    LIST_FIELDS = ["采样日期", "pH值", "溶解氧", "氨氮浓度", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["采样日期", "pH值", "溶解氧"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"记录检测": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = []

    def decorate(self, entry: dict[str, Any]) -> dict[str, Any]:
        view = dict(entry)
        confirmation = linkage.confirmation_receipt(entry)
        view["_confirmation_state"] = "已生效" if linkage.confirmation_effective(entry) else "未生效"
        view["_confirmation_receipt_no"] = (confirmation or {}).get("receipt_no")
        review = linkage.review_round(int(entry.get("id", 0)))
        view["_review_round"] = review.get("round")
        view["_review_state"] = review.get("state")
        view["_reviewed_indicators"] = list(review.get("reviewed_indicators", {}))
        alert_rows = linkage.alerts_for_quality(int(entry.get("id", 0)))
        view["_linked_alert_ids"] = [row.get("id") for row in alert_rows]
        issuance = linkage.issuance_by_quality(int(entry.get("id", 0)))
        view["_issuance_receipt_no"] = (issuance or {}).get("receipt_no")
        view["_issuance_receipt"] = issuance
        original = linkage.original_for_quality(entry)
        if isinstance(original, dict):
            view["_original_status"] = original.get("status", "在库")
            view["_original_station_no"] = original.get("station_no")
            view["_original_no"] = original.get("original_no")
            view["_original_copies"] = dict(original.get("copies") or {})
        return view

    def perform_action(
        self,
        entry_id: int,
        action: str,
        *,
        request_key: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if action != "记录检测":
            return super().perform_action(
                entry_id, action, request_key=request_key, extra=extra)

        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return self._result(False, f"{self.ENTITY} {entry_id} 不存在或已归档")

        conflict = linkage.request_key_conflict(self.MODULE, entry_id, action, request_key)
        if conflict:
            return self._result(
                False, conflict, entry=self.decorate(entry), pending_reason=conflict, blocked=True)

        # 同一笔确认至多生效一次：已有回执时，无论换不换请求号都取回原回执。
        existing = linkage.find_receipt(self.MODULE, entry_id, action, request_key)
        if existing is not None:
            return self._result(
                True,
                "检测确认已生效，取回原确认回执",
                entry=self.decorate(entry),
                receipt=existing,
                duplicate=True,
            )

        if entry.get("status") == "已撤回":
            return self._result(False, "检测记录已撤回，不能确认", entry=self.decorate(entry))

        # 记录检测本身是确认动作：生效后不会再重复推进状态。
        entry["status"] = "已确认"
        entry["pending"] = False
        receipt = linkage.make_receipt(
            module=self.MODULE,
            entry=entry,
            action=action,
            status="已确认",
            prefix=self.RECEIPT_PREFIX,
            request_key=request_key,
            extra={"kind": "检测确认", "request_id": request_key},
        )
        entry["_confirmation_receipt"] = receipt
        entry["_confirmation"] = {
            "request_id": request_key,
            "state": "effective",
            "receipt": receipt,
            "at": receipt["issued_at"],
        }
        linkage.remember_receipt(self.MODULE, entry_id, action, request_key, receipt)
        return self._result(
            True, "检测记录已记录检测，确认回执已开具",
            entry=self.decorate(entry), receipt=receipt)

    # ------------------------------------------------------------
    # 结果未知的原确认 / 异常复核
    # ------------------------------------------------------------

    def confirmation_status(self, entry_id: int, request_key: str | None = None) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        receipt = linkage.find_receipt(self.MODULE, entry_id, "记录检测", request_key)
        if receipt is None:
            receipt = linkage.confirmation_receipt(entry)
        # 服务端状态是最终依据：已有回执或已确认都说明确认已经生效。
        effective = receipt is not None or entry.get("status") == "已确认"
        state = "effective" if effective else "not_effective"
        return {
            "quality_id": entry_id,
            "registration": entry.get("登记编号", ""),
            "request_id": request_key,
            "effective": effective,
            "state": state,
            "state_text": "已生效" if effective else "未生效",
            "receipt": receipt,
            "status": entry.get("status", ""),
            "receipt_no": (receipt or {}).get("receipt_no"),
            # “结果未知”：客户端对同一请求号重试时，服务端没有该请求号的回执，
            # 且业务上尚未生效——此时应提示可重新办理。
            "unknown": request_key is not None and receipt is None and not effective,
            # 未生效时允许重新办理；已生效时重办只会取回同一张回执。
            "can_retry": not effective,
        }

    def review_status(self, entry_id: int) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        return linkage.review_round(entry_id)

    def linked_alerts(self, entry_id: int) -> list[dict[str, Any]] | None:
        if store.find(self.MODULE, entry_id) is None:
            return None
        return [dict(row) for row in linkage.alerts_for_quality(entry_id)]
