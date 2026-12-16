"""Works out what a person typed: a stock, coin, currency or index, so the form needs one field. Unknown text is a
stock."""

import re
from dataclasses import dataclass

from app.market.sources import CurrencySource

COINS = {  # ticker or name -> CoinGecko id
    "BTC": "bitcoin", "ETH": "ethereum", "SOL": "solana", "XRP": "ripple", "ADA": "cardano", "DOGE": "dogecoin",
    "BNB": "binancecoin", "LTC": "litecoin", "DOT": "polkadot", "AVAX": "avalanche-2", "LINK": "chainlink",
    "TRX": "tron", "XLM": "stellar", "BCH": "bitcoin-cash", "ATOM": "cosmos", "TON": "the-open-network",
}  # fmt: skip
COIN_NAMES = {v.upper(): v for v in COINS.values()} | {"BITCOIN": "bitcoin", "ETHEREUM": "ethereum", "SOLANA": "solana"}
CURRENCIES = (  # the ECB's euro-quoted ones
    "USD JPY GBP CHF AUD CAD CNY ILS SEK NOK DKK PLN CZK HUF RON BGN TRY BRL MXN INR KRW SGD HKD NZD ZAR THB IDR "
    "MYR PHP ISK"
).split()
INDICES = {  # typed name -> FRED series
    "SP500": "SP500", "SPX": "SP500", "S&P500": "SP500", "S&P 500": "SP500", "S&P": "SP500",
    "NASDAQ": "NASDAQCOM", "NASDAQCOM": "NASDAQCOM", "NASDAQ100": "NASDAQ100", "DOW": "DJIA", "DJIA": "DJIA",
    "VIX": "VIXCLS", "VIXCLS": "VIXCLS",
}  # fmt: skip
INDEX_NAMES = {"SP500": "S&P 500", "NASDAQCOM": "Nasdaq Composite", "NASDAQ100": "Nasdaq 100", "DJIA": "Dow Jones",
               "VIXCLS": "VIX (market fear)"}  # fmt: skip


@dataclass
class Guess:
    ticker: str
    kind: str
    symbol: str
    name: str


class KindGuess:
    @classmethod
    def of(cls, text: str) -> Guess:
        word = re.sub(r"\s+", " ", text.strip().upper())
        if word in INDICES:
            series = INDICES[word]
            return Guess(series, "index", series, INDEX_NAMES.get(series, series))
        if word in COINS or word in COIN_NAMES:
            coin = COINS.get(word) or COIN_NAMES[word]
            ticker = next((t for t, c in COINS.items() if c == coin), word)
            return Guess(ticker, "crypto", coin, coin.replace("-", " ").title())
        word = {"NIS": "ILS", "SHEKEL": "ILS", "DOLLAR": "USD"}.get(word, word)
        if word in CURRENCIES or word == "EUR":
            return Guess(word, "currency", word, CurrencySource.label(word))
        return Guess(word.replace(" ", ""), "stock", word.replace(" ", ""), "")
