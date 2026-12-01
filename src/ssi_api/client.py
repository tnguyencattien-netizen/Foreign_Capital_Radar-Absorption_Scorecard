import os
import time
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional
import requests
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

# Danh sách rổ VN30 mặc định (dùng làm chuẩn theo dõi)
DEFAULT_VN30 = [
    "ACB", "BCM", "BID", "BVH", "CTG", "FPT", "GAS", "GVR", "HDB", "HPG",
    "MBB", "MSN", "MWG", "PLX", "POW", "SAB", "SHB", "SSB", "SSI", "STB",
    "TCB", "TPB", "VCB", "VHM", "VIB", "VIC", "VJC", "VNM", "VPB", "VRE",
]


class SSIFastConnectClient:
    """Client kết nối SSI FastConnect API v3 (Market Data)."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        api_secret: Optional[str] = None,
        base_url: str = "https://api.ssi.com.vn",
    ):
        self.api_key = api_key or os.getenv("SSI_CONSUMER_ID")
        self.api_secret = api_secret or os.getenv("SSI_CONSUMER_SECRET")
        self.base_url = base_url.rstrip("/")
        self.access_token: Optional[str] = None
        self.token_obtained_at: float = 0.0
        self.session = requests.Session()

    def authenticate(self) -> str:
        """Xác thực lấy Bearer Access Token từ /api/v3/auth/token."""
        if not self.api_key or not self.api_secret:
            raise ValueError("Thiếu SSI_CONSUMER_ID (API Key) hoặc SSI_CONSUMER_SECRET (API Secret) trong tệp .env")

        url = f"{self.base_url}/api/v3/auth/token"
        resp = self.session.post(
            url,
            json={"apiKey": self.api_key, "apiSecret": self.api_secret},
            timeout=15,
        )
        resp.raise_for_status()
        payload = resp.json()
        token = payload.get("accessToken")
        if not token:
            raise RuntimeError(f"Không nhận được accessToken từ SSI: {payload}")

        self.access_token = token
        self.token_obtained_at = time.time()
        return token

    def _get_headers(self) -> Dict[str, str]:
        # Tự động làm mới token sau mỗi 45 phút
        if not self.access_token or (time.time() - self.token_obtained_at > 2700):
            self.authenticate()
        return {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }

    def get_watchlist(self) -> List[str]:
        """Trả về danh sách mã VN30."""
        return DEFAULT_VN30

    def get_securities_summary(self, symbol: str, from_date: str, to_date: str) -> List[Dict]:
        """
        Gọi GET /api/v3/data/securitiesSummary.
        Định dạng ngày bắt buộc: YYYY/MM/DD.
        """
        url = f"{self.base_url}/api/v3/data/securitiesSummary"
        params = {"symbol": symbol, "from": from_date, "to": to_date}
        resp = self.session.get(url, headers=self._get_headers(), params=params, timeout=15)

        if resp.status_code == 401:
            self.authenticate()
            resp = self.session.get(url, headers=self._get_headers(), params=params, timeout=15)

        resp.raise_for_status()
        data = resp.json()
        return data.get("data", []) or []

    @staticmethod
    def _to_float(val, default: float = 0.0) -> float:
        try:
            return float(val) if val not in (None, "", "None") else default
        except (ValueError, TypeError):
            return default

    def normalize_summary_record(self, raw: Dict) -> Dict:
        """Chuẩn hóa bản ghi JSON từ API v3 sang định dạng dùng chung của hệ thống."""
        f_buy_val = self._to_float(raw.get("totalForeignBuyValue"))
        f_sell_val = self._to_float(raw.get("totalForeignSellValue"))
        f_buy_vol = self._to_float(raw.get("totalForeignBuy"))
        f_sell_vol = self._to_float(raw.get("totalForeignSell"))
        total_room = self._to_float(raw.get("totalForeignRoom"))
        remain_room = self._to_float(raw.get("remainForeignRoom"))

        return {
            "symbol": raw.get("symbol", "").upper(),
            "trading_date": str(raw.get("tradingDate", "")).replace("/", "-"),
            "open_price": self._to_float(raw.get("open")),
            "high_price": self._to_float(raw.get("high")),
            "low_price": self._to_float(raw.get("low")),
            "close_price": self._to_float(raw.get("close")),
            "price_change_pct": self._to_float(raw.get("priceChangePercentage")),
            "total_match_vol": self._to_float(raw.get("totalMatch")),
            "total_match_val": self._to_float(raw.get("totalMatchValue")),
            "foreign_buy_vol": f_buy_vol,
            "foreign_sell_vol": f_sell_vol,
            "foreign_net_vol": f_buy_vol - f_sell_vol,
            "foreign_buy_val": f_buy_val,
            "foreign_sell_val": f_sell_val,
            "foreign_net_val": f_buy_val - f_sell_val,
            "total_foreign_room": total_room,
            "remain_foreign_room": remain_room,
            "room_used_pct": ((total_room - remain_room) / total_room * 100.0) if total_room > 0 else 0.0,
            "data_source": "SSI_API_V3",
        }