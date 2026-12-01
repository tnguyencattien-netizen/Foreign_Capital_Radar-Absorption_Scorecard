from unittest.mock import MagicMock

import pytest

from src.analytics.alerts import detect_intraday_reversals, generate_snapshot_alerts
from src.data.cleaner import (
    clean_intraday_record,
    deduplicate_intraday_batch,
    normalize_timestamp_vn,
)
from src.data.database import DatabaseManager
from src.data.mock_generator import seed_mock_database
from src.finance.indicators import (
    calculate_fms,
    calculate_fpr,
    calculate_room_used_pct,
    classify_absorption_state,
    compute_scorecard,
)
from src.ssi_api.client import SSIFastConnectClient


def test_normalize_timestamp_utc_to_vn():
    ts_vn = normalize_timestamp_vn("2026-11-23T02:30:00Z")
    assert ts_vn == "2026-11-23T09:30:00+07:00"


def test_clean_intraday_handles_nulls_and_invalid_room():
    raw = {
        "timestamp_vn": "2026-11-23T09:35:00+07:00",
        "symbol": " fpt ",
        "last_price": "138.5",
        "ref_price": "135.0",
        "total_value": "500,000,000,000",
        "foreign_buy_val": None,
        "foreign_sell_val": "NaN",
        "available_room": 1200,
        "total_room": 1000,
    }
    cleaned = clean_intraday_record(raw)
    assert cleaned is not None
    assert cleaned["symbol"] == "FPT"
    assert cleaned["foreign_buy_val"] == 0.0
    assert cleaned["foreign_sell_val"] == 0.0
    assert cleaned["available_room"] == 1000.0
    assert cleaned["pct_change"] == pytest.approx(2.59, abs=0.01)


def test_deduplicate_batch():
    recs = [
        {"timestamp_vn": "2026-11-23T09:30:00+07:00", "symbol": "VCB", "last_price": 92.0},
        {"timestamp_vn": "2026-11-23T09:30:00+07:00", "symbol": "VCB", "last_price": 92.5},
    ]
    deduped = deduplicate_intraday_batch(recs)
    assert len(deduped) == 1
    assert deduped[0]["last_price"] == 92.5


def test_financial_indicators_formulas_and_edge_cases():
    assert calculate_fpr(100e9, 50e9, 500e9) == 15.0
    assert calculate_fpr(100e9, 50e9, 0.0) == 0.0

    assert calculate_fms(50e9, 10e9, 20e9) == 2.0
    assert calculate_fms(10e9, 10e9, 0.0) == 0.0

    assert calculate_room_used_pct(500, 10000) == 95.0
    assert calculate_room_used_pct(0, 0) == 0.0

    assert classify_absorption_state(pct_change=0.2, fms=2.1, fpr=20.0) == "GOM_AM_THAM"
    assert classify_absorption_state(pct_change=1.8, fms=-2.2, fpr=18.0) == "XA_KEO_GIA"


def test_end_to_end_pipeline_with_mock_data(tmp_path):
    db_file = tmp_path / "test_radar.db"
    seed_mock_database(str(db_file), seed=42)

    db = DatabaseManager(db_file)
    df_snap = db.fetch_latest_intraday_snapshot(trade_date="2026-11-20")
    df_stats = db.fetch_historical_net_stats(lookback_days=10)
    df_series = db.fetch_intraday_series(trade_date="2026-11-20")

    scorecard = compute_scorecard(df_snap, df_stats)
    assert len(scorecard) == 10
    assert {"fpr_pct", "fms_score", "room_used_pct", "absorption_state", "composite_score"}.issubset(
        scorecard.columns
    )

    alerts = generate_snapshot_alerts(scorecard)
    alert_types = {(a.symbol, a.alert_type) for a in alerts}
    assert ("FPT", "ROOM_SQUEEZE") in alert_types
    assert ("MBB", "STEALTH_ACCUMULATION") in alert_types

    reversals = detect_intraday_reversals(df_series, lookback_steps=3)
    assert any(r.symbol == "HPG" and r.alert_type == "INTRADAY_REVERSAL" for r in reversals)


def test_ssi_v3_normalize_summary_record_valid_payload():
    """Kiểm thử chuẩn hóa bản ghi JSON thực tế từ SSI API v3 (/api/v3/data/securitiesSummary)."""
    client = SSIFastConnectClient(api_key="dummy_key", api_secret="dummy_secret")
    raw_v3 = {
        "symbol": "ssi",
        "tradingDate": "2026/11/20",
        "priceChangePercentage": "2.30",
        "open": "19300",
        "high": "20000",
        "low": "19250",
        "close": "20000",
        "totalMatch": "25745000",
        "totalMatchValue": "502464795000",
        "totalForeignBuy": "5933600",
        "totalForeignBuyValue": "116738445000",
        "totalForeignSell": "6827088",
        "totalForeignSellValue": "132541450000",
        "remainForeignRoom": "2104371347",
        "totalForeignRoom": "3003293801",
    }

    rec = client.normalize_summary_record(raw_v3)
    assert rec["symbol"] == "SSI"
    assert rec["trading_date"] == "2026-11-20"
    assert rec["close_price"] == 20000.0
    assert rec["foreign_net_vol"] == pytest.approx(-893488.0)
    assert rec["foreign_net_val"] == pytest.approx(-15803005000.0)
    assert rec["room_used_pct"] == pytest.approx(29.93, abs=0.01)
    assert rec["data_source"] == "SSI_API_V3"


def test_ssi_v3_normalize_summary_record_missing_and_zero_room():
    """Kiểm thử trường hợp biên: trường dữ liệu None/rỗng và totalForeignRoom = 0 (tránh chia cho 0)."""
    client = SSIFastConnectClient(api_key="dummy_key", api_secret="dummy_secret")
    raw_dirty = {
        "symbol": "FPT",
        "tradingDate": "2026/11/23",
        "close": None,
        "totalMatchValue": "",
        "totalForeignBuyValue": "None",
        "totalForeignSellValue": None,
        "remainForeignRoom": "0",
        "totalForeignRoom": "0",
    }

    rec = client.normalize_summary_record(raw_dirty)
    assert rec["close_price"] == 0.0
    assert rec["total_match_val"] == 0.0
    assert rec["foreign_net_val"] == 0.0
    assert rec["room_used_pct"] == 0.0


def test_ssi_v3_authenticate_missing_credentials(monkeypatch):
    """Kiểm thử chặn lỗi an toàn khi thiếu SSI_CONSUMER_ID hoặc SSI_CONSUMER_SECRET."""
    monkeypatch.delenv("SSI_CONSUMER_ID", raising=False)
    monkeypatch.delenv("SSI_CONSUMER_SECRET", raising=False)

    client = SSIFastConnectClient(api_key=None, api_secret=None)
    with pytest.raises(ValueError, match="SSI_CONSUMER_ID"):
        client.authenticate()


def test_ssi_v3_authenticate_and_retry_on_401():
    """Kiểm thử xác thực lấy Bearer Token và tự động cấp lại token khi gặp HTTP 401."""
    client = SSIFastConnectClient(api_key="dummy_key", api_secret="dummy_secret")

    # Giả lập POST /api/v3/auth/token trả về token mới ở mỗi lần gọi
    auth_resp_1 = MagicMock(status_code=200)
    auth_resp_1.json.return_value = {"accessToken": "token_v1"}
    auth_resp_2 = MagicMock(status_code=200)
    auth_resp_2.json.return_value = {"accessToken": "token_v2"}
    client.session.post = MagicMock(side_effect=[auth_resp_1, auth_resp_2])

    # Giả lập GET /api/v3/data/securitiesSummary lần 1 hết hạn (401), lần 2 thành công (200)
    expired_resp = MagicMock(status_code=401)
    ok_resp = MagicMock(status_code=200)
    ok_resp.json.return_value = {"data": [{"symbol": "SSI", "close": "20000"}]}
    client.session.get = MagicMock(side_effect=[expired_resp, ok_resp])

    rows = client.get_securities_summary("SSI", "2026/11/20", "2026/11/23")

    assert len(rows) == 1
    assert rows[0]["symbol"] == "SSI"
    assert client.access_token == "token_v2"
    assert client.session.post.call_count == 2
    assert client.session.get.call_count == 2