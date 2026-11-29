"""跨页业务测试：水质检测 ↔ 预警事件的关联、回执与原件核销。"""
from __future__ import annotations


W1_ID = 7          # 现场仪器签发的超标试算检测
W1_REG = "W1"
NEIGHBOR_ID = 8    # 邻站上报的同编号样本
MANUAL_ALERT_ID = 7  # 人工登记、id 恰好与 W1 相同的无关预警


def _threshold(client, ref=W1_REG):
    response = client.post(f"/api/biz/check-quality-threshold/{ref}")
    assert response.status_code == 200
    return response.json()


def _issue(client, alert_id, **payload):
    body = {"action": "签发预警", **payload}
    response = client.post(f"/api/alert_event/{alert_id}/actions", json=body)
    assert response.status_code == 200
    return response.json()


def _confirm(client, quality_id=W1_ID, request_id="confirm-1"):
    response = client.post(
        f"/api/water_quality/{quality_id}/actions",
        json={"action": "记录检测", "requestId": request_id},
    )
    assert response.status_code == 200
    return response.json()


class TestActualAssociation:
    def test_seed_alerts_are_manual(self, client):
        """种子里的预警事件没有来源字段，不得被当成检测生成的预警。"""
        for alert_id in (1, 2, 3, 4):
            data = client.get(f"/api/biz/alerts/{alert_id}/association").json()
            assert data["associated"] is False
            assert data["quality_id"] is None

    def test_same_id_is_not_association(self, client):
        """预警 id 与检测 id 相同不构成关联。"""
        data = client.get(f"/api/biz/alerts/{MANUAL_ALERT_ID}/association").json()
        assert data["alert_id"] == W1_ID
        assert data["associated"] is False

    def test_threshold_creates_actual_links(self, client):
        payload = _threshold(client)
        assert payload["quality_id"] == W1_ID
        assert payload["associated_alert_ids"]
        for alert_id in payload["associated_alert_ids"]:
            data = client.get(f"/api/biz/alerts/{alert_id}/association").json()
            assert data["associated"] is True
            assert data["quality_id"] == W1_ID

    def test_quality_alerts_use_association(self, client):
        payload = _threshold(client)
        linked = client.get(f"/api/biz/quality/{W1_REG}/alerts").json()
        assert linked["total"] == len(payload["associated_alert_ids"])
        ids = {row["id"] for row in linked["alerts"]}
        assert MANUAL_ALERT_ID not in ids

    def test_threshold_is_idempotent(self, client):
        """同一检测同一规则重复试算不重复生成预警。"""
        first = _threshold(client)
        second = _threshold(client)
        assert len(first["events_created"]) == len(second["events_created"])
        assert [e["id"] for e in first["events_created"]] == [
            e["id"] for e in second["events_created"]
        ]


class TestConfirmationIdempotency:
    def test_confirmation_unknown_before_send(self, client):
        data = client.get(f"/api/biz/quality/{W1_REG}/confirmation").json()
        assert data["effective"] is False
        assert data["state_text"] == "未生效"

    def test_confirmation_retry_returns_same_receipt(self, client):
        first = _confirm(client, request_id="confirm-A")
        assert first["ok"] and first["receipt"]
        second = _confirm(client, request_id="confirm-A")
        assert second["receipt"]["receipt_no"] == first["receipt"]["receipt_no"]
        # 换请求号也不能让同一笔确认再生效一次
        third = _confirm(client, request_id="confirm-B")
        assert third["receipt"]["receipt_no"] == first["receipt"]["receipt_no"]
        assert third["duplicate"] is True

    def test_confirmation_is_effective_after_send(self, client):
        _confirm(client)
        data = client.get(f"/api/biz/quality/{W1_REG}/confirmation").json()
        assert data["effective"] is True


class TestIssuance:
    def test_unconfirmed_detection_leaves_pending_reason(self, client):
        alert_id = _threshold(client)["associated_alert_ids"][0]
        result = _issue(client, alert_id, requestId="iss-blocked")
        assert result["ok"] is False
        assert result["blocked"] is True
        assert result["pending_reason"]
        listed = client.get("/api/alert_event").json()["items"]
        row = next(r for r in listed if r["id"] == alert_id)
        assert row["_pending_reason"]

    def test_pending_reason_clears_after_confirmation(self, client):
        alert_id = _threshold(client)["associated_alert_ids"][0]
        _issue(client, alert_id, requestId="iss-blocked")
        _confirm(client)
        listed = client.get("/api/alert_event").json()["items"]
        row = next(r for r in listed if r["id"] == alert_id)
        # 确认已生效后，旧的“确认未生效”错误不再展示
        assert row["_pending_reason"] is None

    def test_issue_after_confirmation_uses_detection_qualification(self, client):
        alert_id = _threshold(client)["associated_alert_ids"][0]
        _confirm(client)
        result = _issue(client, alert_id, requestId="iss-confirmed")
        assert result["ok"]
        assert result["receipt"]["qualification"]["basis"] == "detection_confirmation"
        assert result["receipt"]["qualification"]["quality_id"] == W1_ID

    def test_issue_is_idempotent(self, client):
        alert_id = _threshold(client)["associated_alert_ids"][0]
        _confirm(client)
        first = _issue(client, alert_id, requestId="iss-1")
        second = _issue(client, alert_id, requestId="iss-1")
        third = _issue(client, alert_id, requestId="iss-2")
        assert second["receipt"]["receipt_no"] == first["receipt"]["receipt_no"]
        assert third["receipt"]["receipt_no"] == first["receipt"]["receipt_no"]
        assert third["duplicate"] is True

    def test_manual_alert_issues_normally(self, client):
        result = _issue(client, MANUAL_ALERT_ID, requestId="iss-manual")
        assert result["ok"]
        assert result["receipt"]["association"] == "manual"
        assert result["receipt"]["qualification"] is None


class TestReceiptRoundTrip:
    def test_quality_retrieves_issuance_receipt(self, client):
        alert_id = _threshold(client)["associated_alert_ids"][0]
        _confirm(client)
        issued = _issue(client, alert_id, requestId="iss-retrieve")
        retrieved = client.get(f"/api/biz/quality/{W1_REG}/issuance-receipt").json()
        assert retrieved["receipt"]["receipt_no"] == issued["receipt"]["receipt_no"]
        assert retrieved["receipt"]["quality_id"] == W1_ID

    def test_review_round_tracks_each_indicator(self, client):
        alert_ids = _threshold(client)["associated_alert_ids"]
        _confirm(client)
        first_receipt = None
        for index, alert_id in enumerate(alert_ids):
            if index == 0:
                first_receipt = _issue(client, alert_id, requestId=f"iss-r-{index}")["receipt"]
            else:
                _issue(client, alert_id, requestId=f"iss-r-{index}")
        review = client.get(f"/api/biz/quality/{W1_REG}/review").json()
        assert review["state"] == "已完成"
        assert review["closed_by_receipt"] == _issue(
            client, alert_ids[-1], requestId="iss-final")["receipt"]["receipt_no"]
        assert len(review["reviewed_indicators"]) == len(alert_ids)
        assert first_receipt["receipt_no"] in {
            item["receipt_no"] for item in review["reviewed_indicators"].values()
        }

    def test_unrelated_alert_does_not_advance_review(self, client):
        alert_ids = _threshold(client)["associated_alert_ids"]
        _confirm(client)
        _issue(client, alert_ids[0], requestId="iss-a")
        before = client.get(f"/api/biz/quality/{W1_REG}/review").json()
        _issue(client, MANUAL_ALERT_ID, requestId="iss-manual")
        after = client.get(f"/api/biz/quality/{W1_REG}/review").json()
        assert set(before["reviewed_indicators"]) == set(after["reviewed_indicators"])
        assert after["state"] == "进行中"


class TestSignedOriginal:
    def _original(self, station="ST-TAIHU-01", no="W1-ORIG-001", signature="sig-W1-ORIG-001"):
        return {"stationNo": station, "originalNo": no, "signature": signature}

    def test_offline_original_issues_without_waiting(self, client):
        alert_id = _threshold(client)["associated_alert_ids"][0]
        client.post("/api/biz/system/original-confirm-service?online=false")
        result = _issue(
            client, alert_id, requestId="iss-original", role="预警岗", copy="站点",
            signedOriginal=self._original(),
        )
        assert result["ok"]
        receipt = result["receipt"]
        assert receipt["qualification"]["basis"] == "signed_original"
        assert receipt["qualification"]["verified_offline"] is True
        assert receipt["waited"] is False
        assert receipt["original_writeoff"]["by"] == "预警岗"
        assert receipt["original_writeoff"]["copy"] == "站点"

    def test_neighbor_same_number_is_not_the_original(self, client):
        alert_id = _threshold(client)["associated_alert_ids"][0]
        client.post("/api/biz/system/original-confirm-service?online=false")
        result = _issue(
            client, alert_id, requestId="iss-neighbor",
            signedOriginal=self._original(station="ST-TAIHU-02", signature="sig-W1-N2"),
        )
        assert result["ok"] is False
        assert result["pending_reason"]

    def test_original_resend_does_not_issue_twice(self, client):
        alert_id = _threshold(client)["associated_alert_ids"][0]
        client.post("/api/biz/system/original-confirm-service?online=false")
        first = _issue(
            client, alert_id, requestId="iss-orig-1",
            signedOriginal=self._original(),
        )
        second = _issue(
            client, alert_id, requestId="iss-orig-2",
            signedOriginal=self._original(),
        )
        assert second["receipt"]["receipt_no"] == first["receipt"]["receipt_no"]
        assert second["duplicate"] is True

    def test_confirmation_resend_creates_no_extra_alerts(self, client):
        alert_ids = _threshold(client)["associated_alert_ids"]
        _confirm(client, request_id="confirm-resend")
        _confirm(client, request_id="confirm-resend")
        linked = client.get(f"/api/biz/quality/{W1_REG}/alerts").json()
        assert linked["total"] == len(alert_ids)


class TestResourceActionContract:
    def test_generic_action_returns_receipt(self, client):
        response = client.post(
            "/api/water_body/2/actions",
            json={"action": "提交确认", "requestId": "wb-2-1"},
        )
        data = response.json()
        assert data["ok"] is True
        assert data["receipt"]["receipt_no"]

    def test_receipt_endpoint(self, client):
        client.post("/api/water_body/2/actions", json={"action": "提交确认", "requestId": "wb-2-2"})
        data = client.get(
            "/api/water_body/2/receipt?action=提交确认&requestId=wb-2-2"
        ).json()
        assert data["ok"] is True
        assert data["receipt"]["request_id"] == "wb-2-2"
