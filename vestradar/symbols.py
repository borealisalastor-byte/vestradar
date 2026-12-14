"""The tradable universe: 64 Vest Markets perpetual markets, mapped to free quote codes.

Vest Markets lists perpetual futures on 41 US stocks/ETFs, 4 US indices, 7 FX
pairs, 4 metals, 3 energy contracts and 5 crypto pairs. Every entry here carries
the provider code we can actually reach without an API key, plus the leverage the
venue advertises, so the risk notes can be computed instead of guessed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

# Leverage tiers advertised by the venue (used only for risk-distance notes).
LEVERAGE_INDEX = 50.0
LEVERAGE_FX = 75.0
LEVERAGE_STOCK = 5.0
LEVERAGE_CRYPTO = 10.0
LEVERAGE_METAL = 15.0
LEVERAGE_ENERGY = 7.5

STOCK_TICKERS: Tuple[str, ...] = (
    "AAPL", "NVDA", "TSLA", "AMZN", "GOOGL", "META", "MSFT", "NFLX", "AMD", "AVGO",
    "TSM", "MU", "INTC", "COIN", "HOOD", "PLTR", "UBER", "SHOP", "SOFI", "RIVN",
    "LCID", "NIO", "BABA", "JD", "PDD", "F", "GM", "JPM", "BAC", "GS",
    "XOM", "CVX", "DIS", "BA", "CRM", "ORCL", "ADBE", "QCOM", "ARM", "SMCI", "IWM",
)

STOCK_NAMES: Dict[str, str] = {
    "AAPL": "苹果", "NVDA": "英伟达", "TSLA": "特斯拉", "AMZN": "亚马逊", "GOOGL": "谷歌",
    "META": "Meta", "MSFT": "微软", "NFLX": "奈飞", "AMD": "AMD", "AVGO": "博通",
    "TSM": "台积电", "MU": "美光", "INTC": "英特尔", "COIN": "Coinbase", "HOOD": "Robinhood",
    "PLTR": "Palantir", "UBER": "Uber", "SHOP": "Shopify", "SOFI": "SoFi", "RIVN": "Rivian",
    "LCID": "Lucid", "NIO": "蔚来", "BABA": "阿里", "JD": "京东", "PDD": "拼多多",
    "F": "福特", "GM": "通用汽车", "JPM": "摩根大通", "BAC": "美国银行", "GS": "高盛",
    "XOM": "埃克森美孚", "CVX": "雪佛龙", "DIS": "迪士尼", "BA": "波音", "CRM": "Salesforce",
    "ORCL": "甲骨文", "ADBE": "Adobe", "QCOM": "高通", "ARM": "Arm", "SMCI": "超微电脑",
    "IWM": "罗素2000ETF",
}


@dataclass(frozen=True)
class Symbol:
    """One monitorable instrument."""

    id: str            # display id, e.g. "AAPL" or "ES" or "EUR-USD"
    name: str
    category: str      # stock | index | fx | metal | energy | crypto
    source: str        # tencent | sina | gate | none
    code: str          # provider specific code
    leverage: float = LEVERAGE_STOCK
    note: str = ""

    @property
    def tradable(self) -> bool:
        return self.source != "none" and bool(self.code)

    @property
    def session(self) -> str:
        """Which session calendar applies."""
        if self.category == "crypto":
            return "crypto"
        if self.category == "fx":
            return "fx"
        if self.category in ("index", "metal", "energy"):
            return "futures"
        return "equity"


def _build() -> List[Symbol]:
    items: List[Symbol] = []

    for ticker in STOCK_TICKERS:
        items.append(
            Symbol(
                id=ticker,
                name=STOCK_NAMES.get(ticker, ticker),
                category="stock",
                source="tencent",
                code="us" + ticker,
                leverage=LEVERAGE_STOCK,
            )
        )

    # Index perpetuals. ES/NQ/YM track CME futures directly; RTY has no free feed we
    # could reach, so it is proxied by IWM (Russell 2000 ETF) and labelled as such.
    items += [
        Symbol("ES", "标普500期货", "index", "sina", "hf_ES", LEVERAGE_INDEX),
        Symbol("NQ", "纳指100期货", "index", "sina", "hf_NQ", LEVERAGE_INDEX),
        Symbol("YM", "道指期货", "index", "sina", "hf_YM", LEVERAGE_INDEX),
        Symbol("RTY", "罗素2000（IWM代理）", "index", "tencent", "usIWM", LEVERAGE_INDEX,
               note="免费源无 RTY 期货报价，使用 IWM ETF 代理"),
    ]

    items += [
        Symbol("EUR-USD", "欧元/美元", "fx", "sina", "fx_seurusd", LEVERAGE_FX),
        Symbol("GBP-USD", "英镑/美元", "fx", "sina", "fx_sgbpusd", LEVERAGE_FX),
        Symbol("JPY-USD", "美元/日元", "fx", "sina", "fx_susdjpy", LEVERAGE_FX),
        Symbol("AUD-USD", "澳元/美元", "fx", "sina", "fx_saudusd", LEVERAGE_FX),
        Symbol("CAD-USD", "美元/加元", "fx", "sina", "fx_susdcad", LEVERAGE_FX),
        Symbol("CHF-USD", "美元/瑞郎", "fx", "sina", "fx_susdchf", LEVERAGE_FX),
        Symbol("NZD-USD", "纽元/美元", "fx", "sina", "fx_snzdusd", LEVERAGE_FX),
    ]

    items += [
        Symbol("GC", "黄金期货", "metal", "sina", "hf_GC", LEVERAGE_METAL),
        Symbol("SI", "白银期货", "metal", "sina", "hf_SI", LEVERAGE_METAL),
        Symbol("HG", "美铜期货", "metal", "sina", "hf_HG", LEVERAGE_METAL),
        Symbol("PL", "铂金期货", "metal", "none", "", LEVERAGE_METAL,
               note="未找到免费实时期货源，可在 config 中填自定义代码"),
    ]

    items += [
        Symbol("CL", "WTI原油", "energy", "sina", "hf_CL", LEVERAGE_ENERGY),
        Symbol("NG", "美国天然气", "energy", "sina", "hf_NG", LEVERAGE_ENERGY),
        Symbol("BZ", "布伦特原油", "energy", "none", "", LEVERAGE_ENERGY,
               note="免费源无布伦特连续合约，可用 CL 近似"),
    ]

    items += [
        Symbol("BTC", "比特币", "crypto", "gate", "BTC_USDT", LEVERAGE_CRYPTO),
        Symbol("ETH", "以太坊", "crypto", "gate", "ETH_USDT", LEVERAGE_CRYPTO),
        Symbol("SOL", "Solana", "crypto", "gate", "SOL_USDT", LEVERAGE_CRYPTO),
        Symbol("HYPE", "Hyperliquid", "crypto", "gate", "HYPE_USDT", LEVERAGE_CRYPTO),
        Symbol("XRP", "瑞波币", "crypto", "gate", "XRP_USDT", LEVERAGE_CRYPTO),
    ]

    return items


CATALOG: List[Symbol] = _build()
BY_ID: Dict[str, Symbol] = {s.id: s for s in CATALOG}
BY_CODE: Dict[Tuple[str, str], Symbol] = {(s.source, s.code): s for s in CATALOG}


def get(symbol_id: str) -> Symbol:
    try:
        return BY_ID[symbol_id.upper()]
    except KeyError as exc:
        raise KeyError(f"unknown symbol: {symbol_id}") from exc


def by_category(category: Optional[str] = None) -> List[Symbol]:
    if category is None:
        return list(CATALOG)
    return [s for s in CATALOG if s.category == category]


def categories() -> List[str]:
    seen: List[str] = []
    for symbol in CATALOG:
        if symbol.category not in seen:
            seen.append(symbol.category)
    return seen


def tradable_count() -> int:
    return sum(1 for s in CATALOG if s.tradable)


def summary() -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for symbol in CATALOG:
        counts[symbol.category] = counts.get(symbol.category, 0) + 1
    return counts