"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class SignedOriginalPayload(BaseModel):
    """现场仪器签发的检测原件。

    原件以「站号 + 原件编号」共同标识；邻站即使上报了同编号样本，
    也会因为站号不同而不能替代本检测的原件。
    """

    model_config = ConfigDict(populate_by_name=True, extra="allow")

    station_no: str | None = Field(
        default=None, validation_alias=AliasChoices("stationNo", "station_no", "站号", "站点", "station"),
    )
    original_no: str | None = Field(
        default=None, validation_alias=AliasChoices("originalNo", "original_no", "原件编号", "编号", "no"),
    )
    signature: str | None = Field(
        default=None, validation_alias=AliasChoices("signature", "签名"),
    )
    copies: list[str] | None = None


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None
    # 办理回执：确认、签发等动作成功后返回；同一笔业务重试时返回同一张回执。
    receipt: dict[str, Any] | None = None
    # 因为前置业务结果未知而暂不能办理时，留下待办原因，便于值班员事后补办。
    pending_reason: str | None = None
    blocked: bool = False
    duplicate: bool = False
    # 签发预警时实际使用的检测资格（来自真实关联，不来自巧合相同的 id）。
    qualification: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")

    action: str
    remark: str | None = None
    # 同一笔业务的幂等键。跨页、断线重试时携带同一个值即可取回原回执，
    # 不会让同一笔确认或预警生效两次。
    request_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "requestId", "request_id", "requestKey", "request_key",
            "idempotencyKey", "idempotency_key", "请求号",
        ),
    )
    confirmation_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("confirmationKey", "confirmation_key", "确认号"),
    )
    signed_original: SignedOriginalPayload | None = Field(
        default=None,
        validation_alias=AliasChoices("signedOriginal", "signed_original", "原件"),
    )
    # 兼容平铺写法，便于脚本直接提交。
    original_station: str | None = Field(
        default=None,
        validation_alias=AliasChoices("originalStation", "original_station", "站号"),
    )
    original_no: str | None = Field(
        default=None,
        validation_alias=AliasChoices("originalNo", "original_no", "原件编号"),
    )
    signature: str | None = Field(
        default=None, validation_alias=AliasChoices("signature", "签名"),
    )
    # 提交方出示的是哪一份原件副本（实验室 / 站点）以及提交岗位。
    copy_name: str | None = Field(
        default=None, validation_alias=AliasChoices("copy", "copy_name", "副本"),
    )
    role: str | None = Field(
        default=None, validation_alias=AliasChoices("role", "岗位"),
    )

    def request_key(self) -> str | None:
        """返回本次动作的幂等键（多种写法取第一个非空值）。"""
        for value in (self.request_id, self.confirmation_key):
            if value and value.strip():
                return value.strip()
        return None

    def original_fields(self) -> dict[str, Any]:
        """把两种原件写法合并成统一结构。"""
        fields: dict[str, Any] = {}
        if self.signed_original is not None:
            fields["station_no"] = self.signed_original.station_no
            fields["original_no"] = self.signed_original.original_no
            fields["signature"] = self.signed_original.signature
            fields["copies"] = self.signed_original.copies
        if self.original_station:
            fields["station_no"] = self.original_station
        if self.original_no:
            fields["original_no"] = self.original_no
        if self.signature:
            fields["signature"] = self.signature
        return {key: value for key, value in fields.items() if value}

    def submitted_original(self) -> bool:
        """请求里是否携带了现场原件。"""
        return bool(self.original_fields())
