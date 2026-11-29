"""预警事件领域服务。

签发预警不是简单的状态流转：它要沿着“实际关联”找到产生这条预警的异常检测，
用那笔检测的确认资格来签发，并在签发后把办理回执交回水质检测、结束对应的
异常复核。没有关联的预警（人工登记）仍按普通资源动作办理。
"""
from __future__ import annotations

from typing import Any

from app.services import linkage
from app.services.base import BaseModuleService
from app.store import store


class AlertEventService(BaseModuleService):
    MODULE = "alert_event"
    ENTITY = "预警通知"
    RECEIPT_PREFIX = "ALIS"
    OPERATION_TERM = "签发预警"
    LIST_FIELDS = ["超标指标", "实测数值", "所属水域", "触发时刻", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["超标指标", "实测数值", "所属水域"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"签发预警": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = []

    def decorate(self, entry: dict[str, Any]) -> dict[str, Any]:
        view = dict(entry)
        quality = linkage.linked_quality(entry)
        view["_source_quality_id"] = linkage.linked_quality_id(entry)
        view["_linked_quality_registration"] = quality.get("登记编号") if quality else None
        view["_linked_quality_status"] = quality.get("status") if quality else None
        view["_association"] = "water_quality" if quality else "manual"
        receipt = linkage.issuance_receipt_for(entry)
        view["_issuance_receipt_no"] = receipt.get("receipt_no") if receipt else None
        pending = linkage.visible_pending(entry, quality)
        view["_pending_reason"] = pending.get("reason") if pending else None
        return view

    # 供路由和前端读取的显式关联信息
    def association(self, entry_id: int) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        quality = linkage.linked_quality(entry)
        return {
            "alert_id": entry_id,
            "associated": quality is not None,
            "quality_id": linkage.linked_quality_id(entry),
            "quality": quality,
            "qualification": (
                linkage.qualification_for(quality, "signed_original"
                                          if linkage.issuance_receipt_for(entry)
                                          and not linkage.confirmation_effective(quality)
                                          else "detection_confirmation")
                if quality else None
            ),
            "pending_reason": (linkage.visible_pending(entry, quality) or {}).get("reason"),
            "receipt": linkage.issuance_receipt_for(entry),
        }

    def perform_action(
        self,
        entry_id: int,
        action: str,
        *,
        request_key: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if action != "签发预警":
            return super().perform_action(
                entry_id, action, request_key=request_key, extra=extra)

        extra = extra or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return self._result(False, f"{self.ENTITY} {entry_id} 不存在或已归档")

        conflict = linkage.request_key_conflict(self.MODULE, entry_id, action, request_key)
        if conflict:
            return self._result(
                False, conflict, entry=self.decorate(entry),
                pending_reason=conflict, blocked=True)

        # 同一笔预警的签发至多生效一次：有任何已开具的签发回执都原样取回。
        existing = linkage.find_receipt(self.MODULE, entry_id, action, request_key)
        if existing is None:
            existing = linkage.issuance_receipt_for(entry)
        if existing is not None:
            return self._result(
                True,
                "预警已签发，取回原预警办理回执",
                entry=self.decorate(entry),
                receipt=existing,
                qualification=existing.get("qualification"),
                duplicate=True,
            )

        if entry.get("status") == "已撤回":
            return self._result(False, "预警已撤回，不能签发", entry=self.decorate(entry))

        quality = linkage.linked_quality(entry)

        # ---------- 人工登记的预警：没有实际关联，按普通动作办理 ----------
        if quality is None:
            entry["status"] = "已确认"
            entry["pending"] = False
            receipt = linkage.make_receipt(
                module=self.MODULE,
                entry=entry,
                action=action,
                status="已确认",
                prefix=self.RECEIPT_PREFIX,
                request_key=request_key,
                extra={"kind": "预警签发", "association": "manual", "qualification": None},
            )
            entry["_issuance_receipt"] = receipt
            linkage.resolve_pending(entry)
            linkage.remember_receipt(self.MODULE, entry_id, action, request_key, receipt)
            return self._result(
                True, "预警已签发（人工登记，无关联检测）",
                entry=self.decorate(entry), receipt=receipt)

        # ---------- 由异常检测生成的预警：按实际关联的检测资格签发 ----------
        original_fields = extra.get("original_fields") or {}
        confirmed = linkage.confirmation_effective(quality)
        original_ok = False
        original_error = ""
        if not confirmed and original_fields:
            original_ok, original_error = linkage.validate_original(quality, original_fields)

        if not confirmed and not original_ok:
            if original_fields and original_error:
                reason = f"原件校验未通过：{original_error}"
            else:
                reason = "关联检测的确认尚未生效，请先完成记录检测，或持签名原件现场提交"
            linkage.remember_pending(entry, reason, alert_id=entry_id)
            return self._result(
                False,
                f"暂不能签发：{reason}",
                entry=self.decorate(entry),
                pending_reason=reason,
                blocked=True,
            )

        basis = "detection_confirmation" if confirmed else "signed_original"
        qualification = linkage.qualification_for(quality, basis)

        writeoff = None
        if not confirmed and original_ok:
            # 原确认服务暂时不可查询时，不等待在线核验：凭现场签名原件受理，
            # 核销提交方出示的那一份副本（站点出示则核销站点副本）。
            linkage.bind_original(quality, original_fields)
            copy_name = str(extra.get("copy") or "站点")
            role = str(extra.get("role") or "预警岗")
            writeoff = linkage.write_off_original(
                quality, original_fields, copy_name=copy_name, by=role, role=role)
            qualification["original_writeoff"] = writeoff
            qualification["original_service"] = (
                "online" if linkage.original_service_online() else "offline"
            )
            qualification["verified_offline"] = not linkage.original_service_online()

        entry["status"] = "已确认"
        entry["pending"] = False
        receipt = linkage.make_receipt(
            module=self.MODULE,
            entry=entry,
            action=action,
            status="已确认",
            prefix=self.RECEIPT_PREFIX,
            request_key=request_key,
            extra={
                "kind": "预警签发",
                "association": "water_quality",
                "quality_id": int(quality.get("id", 0)),
                "quality_registration": quality.get("登记编号", ""),
                "indicator": entry.get("超标指标", ""),
                "measured_value": entry.get("实测数值", ""),
                "qualification": qualification,
                "original_writeoff": writeoff,
                # 本笔签发是否需要等待：有检测确认或现场原件时都无需等待。
                "waited": False,
            },
        )
        entry["_issuance_receipt"] = receipt
        linkage.resolve_pending(entry)
        linkage.remember_receipt(self.MODULE, entry_id, action, request_key, receipt)

        # 把该预警登记进检测的异常复核轮次，并标记对应指标复核完成。
        linkage.register_alert_for_quality(quality, entry)
        linkage.complete_indicator_review(
            int(quality.get("id", 0)), entry, receipt)

        return self._result(
            True,
            "预警已签发，预警办理回执已交回水质检测",
            entry=self.decorate(entry),
            receipt=receipt,
            qualification=qualification,
        )
