import os
import sys
import json
import time
import argparse
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import websocket
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from src.ssi_api.client import SSIFastConnectClient
from src.data.database import DatabaseManager

load_dotenv(ROOT_DIR / ".env")

Path(ROOT_DIR / "logs").mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(ROOT_DIR / "logs" / "collector.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger("run_collector")
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
WS_URL = "wss://stream.ssi.com.vn/ws/v3"

# Phân ngành chuẩn cho 30 mã VN30 để hiển thị Heatmap ngành trên Dashboard
VN30_SECTORS = [
    {"symbol": "ACB", "company_name": "Ngân hàng Á Châu", "sector": "Ngân hàng", "exchange": "HOSE"},
    {"symbol": "BCM", "company_name": "Becamex IDC", "sector": "Bất động sản", "exchange": "HOSE"},
    {"symbol": "BID", "company_name": "BIDV", "sector": "Ngân hàng", "exchange": "HOSE"},
    {"symbol": "BVH", "company_name": "Tập đoàn Bảo Việt", "sector": "Bảo hiểm", "exchange": "HOSE"},
    {"symbol": "CTG", "company_name": "VietinBank", "sector": "Ngân hàng", "exchange": "HOSE"},
    {"symbol": "FPT", "company_name": "FPT Corp", "sector": "Công nghệ", "exchange": "HOSE"},
    {"symbol": "GAS", "company_name": "PV Gas", "sector": "Dầu khí & Tiện ích", "exchange": "HOSE"},
    {"symbol": "GVR", "company_name": "Tập đoàn Cao su VN", "sector": "Nguyên vật liệu", "exchange": "HOSE"},
    {"symbol": "HDB", "company_name": "HDBank", "sector": "Ngân hàng", "exchange": "HOSE"},
    {"symbol": "HPG", "company_name": "Tập đoàn Hòa Phát", "sector": "Thép & Vật liệu", "exchange": "HOSE"},
    {"symbol": "MBB", "company_name": "MBBank", "sector": "Ngân hàng", "exchange": "HOSE"},
    {"symbol": "MSN", "company_name": "Tập đoàn Masan", "sector": "Tiêu dùng & Bán lẻ", "exchange": "HOSE"},
    {"symbol": "MWG", "company_name": "Thế Giới Di Động", "sector": "Tiêu dùng & Bán lẻ", "exchange": "HOSE"},
    {"symbol": "PLX", "company_name": "Petrolimex", "sector": "Dầu khí & Tiện ích", "exchange": "HOSE"},
    {"symbol": "POW", "company_name": "PV Power", "sector": "Dầu khí & Tiện ích", "exchange": "HOSE"},
    {"symbol": "SAB", "company_name": "Sabeco", "sector": "Tiêu dùng & Bán lẻ", "exchange": "HOSE"},
    {"symbol": "SHB", "company_name": "Ngân hàng SHB", "sector": "Ngân hàng", "exchange": "HOSE"},
    {"symbol": "SSB", "company_name": "SeABank", "sector": "Ngân hàng", "exchange": "HOSE"},
    {"symbol": "SSI", "company_name": "Chứng khoán SSI", "sector": "Chứng khoán", "exchange": "HOSE"},
    {"symbol": "STB", "company_name": "Sacombank", "sector": "Ngân hàng", "exchange": "HOSE"},
    {"symbol": "TCB", "company_name": "Techcombank", "sector": "Ngân hàng", "exchange": "HOSE"},
    {"symbol": "TPB", "company_name": "TPBank", "sector": "Ngân hàng", "exchange": "HOSE"},
    {"symbol": "VCB", "company_name": "Vietcombank", "sector": "Ngân hàng", "exchange": "HOSE"},
    {"symbol": "VHM", "company_name": "Vinhomes", "sector": "Bất động sản", "exchange": "HOSE"},
    {"symbol": "VIB", "company_name": "Ngân hàng VIB", "sector": "Ngân hàng", "exchange": "HOSE"},
    {"symbol": "VIC", "company_name": "Vingroup", "sector": "Bất động sản", "exchange": "HOSE"},
    {"symbol": "VJC", "company_name": "Vietjet Air", "sector": "Hàng không", "exchange": "HOSE"},
    {"symbol": "VNM", "company_name": "Vinamilk", "sector": "Tiêu dùng & Bán lẻ", "exchange": "HOSE"},
    {"symbol": "VPB", "company_name": "VPBank", "sector": "Ngân hàng", "exchange": "HOSE"},
    {"symbol": "VRE", "company_name": "Vincom Retail", "sector": "Bất động sản", "exchange": "HOSE"},
]


def _to_float(val, default: float = 0.0) -> float:
    try:
        return float(val) if val not in (None, "", "None") else default
    except (ValueError, TypeError):
        return default


def collect_history(client: SSIFastConnectClient, db: DatabaseManager, days: int = 35):
    """Tải dữ liệu lịch sử EOD (20+ phiên gần nhất) cho rổ VN30 qua REST API v3."""
    now = datetime.now(VN_TZ)
    from_str = (now - timedelta(days=days)).strftime("%Y/%m/%d")
    to_str = now.strftime("%Y/%m/%d")
    symbols = client.get_watchlist()

    logger.info(f"Bắt đầu tải lịch sử ({from_str} -> {to_str}) cho {len(symbols)} mã VN30...")
    records = []

    for sym in symbols:
        try:
            raw_list = client.get_securities_summary(sym, from_str, to_str)
            for raw in raw_list:
                rec = client.normalize_summary_record(raw)
                records.append({
                    "symbol": rec["symbol"],
                    "trade_date": rec["trading_date"],
                    "close_price": rec["close_price"],
                    "total_value": rec["total_match_val"],
                    "foreign_buy_val": rec["foreign_buy_val"],
                    "foreign_sell_val": rec["foreign_sell_val"],
                    "foreign_net_val": rec["foreign_net_val"],
                    "source": "SSI_API_V3",
                })
            time.sleep(0.15)
        except Exception as e:
            logger.warning(f"Lỗi tải lịch sử mã {sym}: {e}")

    saved = db.upsert_daily_history(records)
    logger.info(f"Hoàn tất tải lịch sử! Đã lưu {saved} bản ghi vào `daily_history_ssi`.")


def collect_intraday_ws(client: SSIFastConnectClient, db: DatabaseManager, interval: int = 60):
    """Thu thập dữ liệu khối ngoại & khớp lệnh thời gian thực qua WebSocket SSI v3."""
    symbols = client.get_watchlist()
    topics = [f"room.{s}" for s in symbols] + [f"trade.{s}@tick" for s in symbols]

    state = {}
    state_lock = threading.Lock()
    stop_event = threading.Event()

    # Tải giá tham chiếu (đóng cửa phiên gần nhất) từ daily_history_ssi
    ref_prices = {}
    with db.get_connection() as conn:
        rows = conn.execute("""
            SELECT symbol, close_price FROM daily_history_ssi
            WHERE (symbol, trade_date) IN (
                SELECT symbol, MAX(trade_date) FROM daily_history_ssi GROUP BY symbol
            )
        """).fetchall()
        for row in rows:
            cp = row["close_price"] if isinstance(row, dict) or hasattr(row, "keys") else row[1]
            sym = row["symbol"] if isinstance(row, dict) or hasattr(row, "keys") else row[0]
            if cp and cp > 0:
                ref_prices[sym] = float(cp)

    def flush_loop():
        while not stop_event.is_set():
            time.sleep(interval)
            now = datetime.now(VN_TZ)
            ts_vn = now.strftime("%Y-%m-%d %H:%M:%S")
            trade_date = now.strftime("%Y-%m-%d")

            with state_lock:
                snapshot = {k: dict(v) for k, v in state.items()}

            if not snapshot:
                logger.info(f"[{now.strftime('%H:%M:%S')}] Đang chờ bản tin WebSocket đầu tiên từ SSI...")
                continue

            batch = []
            for sym, d in snapshot.items():
                f_buy_vol = d.get("foreign_buy_vol", 0.0)
                f_sell_vol = d.get("foreign_sell_vol", 0.0)
                f_buy_val = d.get("foreign_buy_val", 0.0)
                f_sell_val = d.get("foreign_sell_val", 0.0)
                ref_p = ref_prices.get(sym, 0.0)
                last_p = d.get("last_price", ref_p)
                pct_chg = ((last_p - ref_p) / ref_p * 100.0) if (ref_p > 0 and last_p > 0) else 0.0

                batch.append({
                    "timestamp_vn": ts_vn,
                    "trade_date": trade_date,
                    "symbol": sym,
                    "last_price": last_p,
                    "ref_price": ref_p,
                    "pct_change": round(pct_chg, 2),
                    "total_volume": d.get("total_volume", 0.0),
                    "total_value": d.get("total_value", 0.0),
                    "foreign_buy_vol": f_buy_vol,
                    "foreign_sell_vol": f_sell_vol,
                    "foreign_buy_val": f_buy_val,
                    "foreign_sell_val": f_sell_val,
                    "foreign_net_val": f_buy_val - f_sell_val,
                    "available_room": d.get("available_room", 0.0),
                    "total_room": d.get("total_room", 0.0),
                    "source": "SSI_WS_V3",
                })

            saved = db.insert_intraday_records(batch)
            logger.info(f"[{now.strftime('%H:%M:%S')}] Đã lưu {saved}/{len(symbols)} mã VN30 vào `stock_foreign_intraday`.")

    flusher = threading.Thread(target=flush_loop, daemon=True)
    flusher.start()

    logger.info(f"Bắt đầu luồng WebSocket SSI v3 cho {len(symbols)} mã VN30 (ghi SQLite mỗi {interval}s). Nhấn Ctrl+C để dừng.")

    while not stop_event.is_set():
        try:
            token = client.authenticate()
            ws = websocket.create_connection(
                WS_URL,
                header=[f"Authorization: Bearer {token}"],
                timeout=35,
            )
            ws.send(json.dumps({
                "method": "SUBSCRIBE",
                "channel": "DATA",
                "topics": topics,
            }))
            logger.info(f"Đã kết nối WebSocket và đăng ký {len(topics)} topics (room + trade) thành công!")
            last_ping = time.time()

            while not stop_event.is_set():
                if time.time() - last_ping >= 25:
                    ws.send(json.dumps({"method": "PING", "channel": "HEARTBEAT"}))
                    last_ping = time.time()

                try:
                    raw_msg = ws.recv()
                except websocket.WebSocketTimeoutException:
                    continue

                if not raw_msg:
                    continue

                msg = json.loads(raw_msg)
                topic = msg.get("topic", "")
                data = msg.get("data")
                if not isinstance(data, dict):
                    continue

                sym = str(data.get("s", "")).upper()
                if sym not in symbols:
                    continue

                with state_lock:
                    rec = state.setdefault(sym, {})
                    if topic.startswith("room."):
                        rec["total_room"] = _to_float(data.get("tr"))
                        rec["available_room"] = _to_float(data.get("cr"))
                        rec["foreign_buy_vol"] = _to_float(data.get("bq"))
                        rec["foreign_buy_val"] = _to_float(data.get("bv"))
                        rec["foreign_sell_vol"] = _to_float(data.get("sq"))
                        rec["foreign_sell_val"] = _to_float(data.get("sv"))
                    elif topic.startswith("trade."):
                        p = _to_float(data.get("p"))
                        a = _to_float(data.get("a"))
                        v = _to_float(data.get("v"))
                        if p > 0:
                            rec["last_price"] = p
                        if v > 0:
                            rec["total_volume"] = v
                            rec["total_value"] = v * (a if a > 0 else p)

        except KeyboardInterrupt:
            stop_event.set()
            logger.info("Đã dừng thu thập theo yêu cầu người dùng (Ctrl+C).")
            break
        except Exception as e:
            logger.warning(f"Mất kết nối WebSocket ({e}). Tự động kết nối lại sau 5 giây...")
            time.sleep(5)


def main():
    parser = argparse.ArgumentParser(description="Thu thập dữ liệu khối ngoại VN30 từ SSI API v3")
    parser.add_argument("--history-only", action="store_true", help="Chỉ tải lịch sử EOD rồi thoát")
    parser.add_argument("--skip-history", action="store_true", help="Bỏ qua tải lịch sử, chạy thẳng WebSocket nội ngày")
    parser.add_argument("--interval", type=int, default=60, help="Chu kỳ lưu SQLite nội ngày (giây), mặc định 60s")
    args = parser.parse_args()

    db_path = os.getenv("DB_PATH", "data/foreign_radar.db")
    db = DatabaseManager(db_path)
    db.upsert_ticker_sectors(VN30_SECTORS)

    client = SSIFastConnectClient()
    logger.info("Bước 1/3: Đang xác thực Access Token với SSI API v3...")
    client.authenticate()
    logger.info("Xác thực SSI API v3 thành công!")

    if not args.skip_history:
        logger.info("Bước 2/3: Đang tải dữ liệu lịch sử EOD...")
        collect_history(client, db)

    if not args.history_only:
        logger.info("Bước 3/3: Chuyển sang thu thập nội ngày qua WebSocket Streaming...")
        collect_intraday_ws(client, db, interval=args.interval)


if __name__ == "__main__":
    main()