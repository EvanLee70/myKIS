"""한국투자증권 KIS Open API 실전 계좌 클라이언트 (국내·미국)."""
import asyncio
import time
from datetime import datetime, timedelta
import httpx
from .config import settings
from . import db

# 미국 거래소 코드: 주문용과 시세용이 다름
US_ORDER_TO_QUOTE = {"NASD": "NAS", "NYSE": "NYS", "AMEX": "AMS"}


def _f(d: dict, *keys, default=0.0) -> float:
    for k in keys:
        v = d.get(k)
        if v not in (None, ""):
            try:
                return float(v)
            except (TypeError, ValueError):
                pass
    return default


class KISError(Exception):
    pass


class KIS:
    def __init__(self, client: httpx.AsyncClient | None = None):
        self.s = settings
        self.http = client or httpx.AsyncClient(base_url=self.s.kis_base_url, timeout=20)
        self._lock = asyncio.Lock()
        self._last_call = 0.0

    # ---------- 인증 ----------
    async def token(self) -> str:
        cached = db.kv_get("kis_token")
        if cached and cached.get("exp", 0) > time.time() + 600:
            return cached["token"]
        r = await self.http.post("/oauth2/tokenP", json={
            "grant_type": "client_credentials",
            "appkey": self.s.kis_app_key, "appsecret": self.s.kis_app_secret})
        j = r.json()
        if "access_token" not in j:
            raise KISError(f"토큰 발급 실패: {j}")
        db.kv_set("kis_token", {"token": j["access_token"],
                                "exp": time.time() + int(j.get("expires_in", 86400))})
        return j["access_token"]

    async def _call(self, method: str, path: str, tr_id: str, params=None, body=None) -> dict:
        async with self._lock:  # 초당 호출 제한 대응
            wait = 0.12 - (time.monotonic() - self._last_call)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_call = time.monotonic()
        headers = {
            "content-type": "application/json; charset=utf-8",
            "authorization": f"Bearer {await self.token()}",
            "appkey": self.s.kis_app_key, "appsecret": self.s.kis_app_secret,
            "tr_id": tr_id, "custtype": "P",
        }
        r = await self.http.request(method, path, headers=headers, params=params, json=body)
        try:
            j = r.json()
        except ValueError:
            raise KISError(f"{tr_id} 응답 해석 실패: HTTP {r.status_code}")
        if j.get("rt_cd") not in ("0", None):
            raise KISError(f"{tr_id} 실패: {j.get('msg_cd')} {j.get('msg1')}")
        return j

    def _acct(self) -> dict:
        return {"CANO": self.s.cano, "ACNT_PRDT_CD": self.s.acnt_prdt_cd}

    # ---------- 국내 ----------
    async def kr_balance(self) -> dict:
        j = await self._call("GET", "/uapi/domestic-stock/v1/trading/inquire-balance", "TTTC8434R", params={
            **self._acct(), "AFHR_FLPR_YN": "N", "OFL_YN": "", "INQR_DVSN": "02", "UNPR_DVSN": "01",
            "FUND_STTL_ICLD_YN": "N", "FNCG_AMT_AUTO_RDPT_YN": "N", "PRCS_DVSN": "00",
            "CTX_AREA_FK100": "", "CTX_AREA_NK100": ""})
        holdings = []
        for h in j.get("output1", []):
            qty = int(_f(h, "hldg_qty"))
            if qty <= 0:
                continue
            holdings.append({
                "market": "KR", "symbol": h.get("pdno"), "name": h.get("prdt_name"), "exchange": "KRX",
                "qty": qty, "avg_price": _f(h, "pchs_avg_pric"), "price": _f(h, "prpr"),
                "value": _f(h, "evlu_amt"), "pnl": _f(h, "evlu_pfls_amt"), "pnl_rate": _f(h, "evlu_pfls_rt"),
                "currency": "KRW"})
        o2 = (j.get("output2") or [{}])[0]
        return {"holdings": holdings,
                "cash": _f(o2, "prvs_rcdl_excc_amt", "dnca_tot_amt"),  # D+2 예수금 우선
                "total": _f(o2, "tot_evlu_amt")}

    async def kr_quote(self, symbol: str) -> dict:
        j = await self._call("GET", "/uapi/domestic-stock/v1/quotations/inquire-price", "FHKST01010100",
                             params={"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": symbol})
        o = j.get("output", {})
        return {"symbol": symbol, "exchange": "KRX", "name": o.get("bstp_kor_isnm", ""),
                "price": _f(o, "stck_prpr"), "change_rate": _f(o, "prdy_ctrt"),
                "volume": _f(o, "acml_vol"), "per": _f(o, "per"), "pbr": _f(o, "pbr")}

    async def kr_daily(self, symbol: str, days: int = 30) -> list[float]:
        end = datetime.now()
        j = await self._call("GET", "/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice",
                             "FHKST03010100", params={
                                 "FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": symbol,
                                 "FID_INPUT_DATE_1": (end - timedelta(days=days * 2)).strftime("%Y%m%d"),
                                 "FID_INPUT_DATE_2": end.strftime("%Y%m%d"),
                                 "FID_PERIOD_DIV_CODE": "D", "FID_ORG_ADJ_PRC": "0"})
        rows = j.get("output2", [])[:days]
        return [_f(r, "stck_clpr") for r in reversed(rows)]

    async def kr_order(self, symbol: str, side: str, qty: int) -> dict:
        # 시장가 주문. 매수 TTTC0012U, 매도 TTTC0011U
        tr = "TTTC0012U" if side == "buy" else "TTTC0011U"
        j = await self._call("POST", "/uapi/domestic-stock/v1/trading/order-cash", tr, body={
            **self._acct(), "PDNO": symbol, "ORD_DVSN": "01", "ORD_QTY": str(qty), "ORD_UNPR": "0"})
        return {"order_id": (j.get("output") or {}).get("ODNO", ""), "message": j.get("msg1", "")}

    # ---------- 미국 ----------
    async def us_balance(self) -> dict:
        holdings = []
        for excg in ("NASD", "NYSE", "AMEX"):
            j = await self._call("GET", "/uapi/overseas-stock/v1/trading/inquire-balance", "TTTS3012R", params={
                **self._acct(), "OVRS_EXCG_CD": excg, "TR_CRCY_CD": "USD",
                "CTX_AREA_FK200": "", "CTX_AREA_NK200": ""})
            for h in j.get("output1", []):
                qty = int(_f(h, "ovrs_cblc_qty"))
                if qty <= 0:
                    continue
                sym = h.get("ovrs_pdno")
                if any(x["symbol"] == sym for x in holdings):
                    continue
                holdings.append({
                    "market": "US", "symbol": sym, "name": h.get("ovrs_item_name"),
                    "exchange": h.get("ovrs_excg_cd") or excg, "qty": qty,
                    "avg_price": _f(h, "pchs_avg_pric"), "price": _f(h, "now_pric2"),
                    "value": _f(h, "ovrs_stck_evlu_amt"), "pnl": _f(h, "frcr_evlu_pfls_amt"),
                    "pnl_rate": _f(h, "evlu_pfls_rt"), "currency": "USD"})
        cash_usd, rate = 0.0, 0.0
        try:
            j = await self._call("GET", "/uapi/overseas-stock/v1/trading/inquire-present-balance", "CTRP6504R",
                                 params={**self._acct(), "WCRC_FRCR_DVSN_CD": "02", "NATN_CD": "840",
                                         "TR_MKET_CD": "00", "INQR_DVSN_CD": "00"})
            for c in j.get("output2", []):
                if c.get("crcy_cd") == "USD":
                    cash_usd = _f(c, "frcr_dncl_amt_2", "frcr_drwg_psbl_amt_1")
                    rate = _f(c, "frst_bltn_exrt", "bass_exrt")
        except KISError:
            pass
        return {"holdings": holdings, "cash": cash_usd, "fx": rate or 1400.0,
                "total": cash_usd + sum(h["value"] for h in holdings)}

    async def us_quote(self, symbol: str, exchange: str = "") -> dict:
        tries = [exchange] if exchange in US_ORDER_TO_QUOTE else list(US_ORDER_TO_QUOTE)
        for ex in tries:
            j = await self._call("GET", "/uapi/overseas-price/v1/quotations/price", "HHDFS00000300",
                                 params={"AUTH": "", "EXCD": US_ORDER_TO_QUOTE[ex], "SYMB": symbol})
            o = j.get("output", {})
            price = _f(o, "last")
            if price > 0:
                return {"symbol": symbol, "exchange": ex, "price": price,
                        "change_rate": _f(o, "rate"), "volume": _f(o, "tvol")}
        raise KISError(f"미국 종목 시세 없음: {symbol}")

    async def us_daily(self, symbol: str, exchange: str, days: int = 30) -> list[float]:
        j = await self._call("GET", "/uapi/overseas-price/v1/quotations/dailyprice", "HHDFS76240000", params={
            "AUTH": "", "EXCD": US_ORDER_TO_QUOTE.get(exchange, "NAS"), "SYMB": symbol,
            "GUBN": "0", "BYMD": "", "MODP": "1"})
        rows = j.get("output2", [])[:days]
        return [_f(r, "clos") for r in reversed(rows)]

    async def us_order(self, symbol: str, exchange: str, side: str, qty: int, price: float) -> dict:
        # 미국 정규장은 지정가만 가능. 매수 TTTT1002U, 매도 TTTT1006U
        tr = "TTTT1002U" if side == "buy" else "TTTT1006U"
        j = await self._call("POST", "/uapi/overseas-stock/v1/trading/order", tr, body={
            **self._acct(), "OVRS_EXCG_CD": exchange, "PDNO": symbol, "ORD_QTY": str(qty),
            "OVRS_ORD_UNPR": f"{price:.2f}", "ORD_SVR_DVSN_CD": "0", "ORD_DVSN": "00"})
        return {"order_id": (j.get("output") or {}).get("ODNO", ""), "message": j.get("msg1", "")}

    # ---------- 공통 ----------
    async def portfolio(self) -> dict:
        """국내·미국 합산 포트폴리오 (원화 환산)."""
        kr = await self.kr_balance()
        us = await self.us_balance()
        fx = us["fx"]
        equity = kr["total"] + us["total"] * fx
        return {"kr": kr, "us": us, "fx": fx, "equity_krw": equity}

    async def quote(self, market: str, symbol: str, exchange: str = "") -> dict:
        return await (self.kr_quote(symbol) if market == "KR" else self.us_quote(symbol, exchange))

    async def daily(self, market: str, symbol: str, exchange: str = "") -> list[float]:
        return await (self.kr_daily(symbol) if market == "KR" else self.us_daily(symbol, exchange))
