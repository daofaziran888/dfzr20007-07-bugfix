"""模块服务基类：共享查询、登记、动作和统计骨架，业务差异留在各模块文件。"""
from __future__ import annotations

from typing import Any

from app.services import linkage
from app.store import store


class BaseModuleService:
    MODULE = ""
    ENTITY = ""
    RECEIPT_PREFIX = "BIZ"
    LIST_FIELDS: list[str] = []
    REQUIRED_FIELDS: list[str] = []
    STATUS_ORDER: list[str] = []
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []

    # ------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------

    def decorate(self, entry: dict[str, Any]) -> dict[str, Any]:
        """给记录补充只读的关联/回执字段；默认原样返回。"""
        return entry

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = [self.decorate(row) for row in store.rows(self.MODULE)]
        for field, expected in (filters or {}).items():
            if field in self.LIST_FIELDS:
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword and self.LIST_FIELDS:
            field = self.LIST_FIELDS[0]
            rows = [row for row in rows if keyword.casefold() in str(row.get(field, "")).casefold()]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        return self.decorate(entry) if entry is not None else None

    def resolve(self, reference: Any) -> dict[str, Any] | None:
        """按数字 id 或登记编号查找记录。"""
        return linkage.resolve_entry(self.MODULE, reference)

    # ------------------------------------------------------------
    # 登记
    # ------------------------------------------------------------

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        # 允许调用方显式带入跨模块来源（_source_*）、原件等内部字段，
        # 便于按实际关联建立记录；普通表单不会提交这些字段。
        entry.update({
            str(key): value for key, value in values.items()
            if str(key).startswith("_")
        })
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    # ------------------------------------------------------------
    # 动作
    # ------------------------------------------------------------

    @staticmethod
    def _result(
        ok: bool,
        message: str,
        *,
        entry: dict[str, Any] | None = None,
        receipt: dict[str, Any] | None = None,
        qualification: dict[str, Any] | None = None,
        pending_reason: str | None = None,
        blocked: bool = False,
        duplicate: bool = False,
    ) -> dict[str, Any]:
        return {
            "ok": ok,
            "message": message,
            "entry": entry,
            "receipt": receipt,
            "qualification": qualification,
            "pending_reason": pending_reason,
            "blocked": blocked,
            "duplicate": duplicate,
        }

    def perform_action(
        self,
        entry_id: int,
        action: str,
        *,
        request_key: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """执行通用状态流转，并登记办理回执。

        回执按「业务对象 + 请求号」登记：同一笔业务跨页或断线重试时
        取回原回执，不再重复生效。
        """
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return self._result(False, f"{self.ENTITY} {entry_id} 不存在或已归档")

        target = self.ACTION_RULES.get(action)
        if target is None:
            return self._result(False, f"动作「{action}」不属于{self.MODULE}可执行范围")

        conflict = linkage.request_key_conflict(self.MODULE, entry_id, action, request_key)
        if conflict:
            return self._result(False, conflict, entry=entry, pending_reason=conflict, blocked=True)

        existing = linkage.find_receipt(self.MODULE, entry_id, action, request_key)
        if existing is not None:
            return self._result(
                True,
                f"{self.ENTITY}已{action}，取回原办理回执",
                entry=self.decorate(entry),
                receipt=existing,
                duplicate=True,
            )

        entry["status"] = target
        entry["pending"] = target != self.STATUS_ORDER[-1]
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        receipt = linkage.make_receipt(
            module=self.MODULE,
            entry=entry,
            action=action,
            status=target,
            prefix=self.RECEIPT_PREFIX,
            request_key=request_key,
        )
        linkage.remember_receipt(self.MODULE, entry_id, action, request_key, receipt)
        return self._result(
            True, f"{self.ENTITY}已{action}", entry=self.decorate(entry), receipt=receipt)

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        """兼容旧调用方的二元返回。"""
        result = self.perform_action(entry_id, action)
        return result.get("entry"), str(result.get("message", ""))

    def receipt_for(
        self, entry_id: int, action: str | None = None, request_key: str | None = None,
    ) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        if action:
            return linkage.find_receipt(self.MODULE, entry_id, action, request_key)
        # 未指定动作时，按本模块当前对象上挂载的最新回执返回。
        for key in ("_issuance_receipt", "_confirmation_receipt"):
            value = entry.get(key)
            if isinstance(value, dict):
                return value
        return None

    # ------------------------------------------------------------
    # 统计
    # ------------------------------------------------------------

    def domain_snapshot(self) -> dict[str, Any]:
        """返回本模块的状态统计与业务对象，供其他模块读取。"""
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        return {
            "module": self.MODULE,
            "entity": self.ENTITY,
            "artifact": f"{self.ENTITY}状态记录",
            "count": len(rows),
            "by_status": by_status,
            "abnormal": sum(1 for row in rows if row.get("abnormal")),
        }
