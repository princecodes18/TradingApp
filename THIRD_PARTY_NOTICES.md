# Third-party notices

## market-lab

Parts of `app/market/industries.py` (the plain-language industry and economic-driver table) are copied from
[market-lab](https://github.com/heysanjeevv/market-lab). The NSE / Google News fetching approach in `app/market/`
follows the same project. The industry table uses the following MIT license.

```
MIT License

Copyright (c) 2026 Market Lab contributors

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
documentation files (the "Software"), to deal in the Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and
to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of
the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
```

## Chart rendering

[TradingView Lightweight Charts™](https://www.tradingview.com/lightweight-charts/) v5.3.0 is included in
[the vendor directory](app/static/vendor/lightweight-charts.standalone.production.js). The distribution
header credits TradingView, Inc. (2026). Its upstream [notice](docs/licenses/Lightweight-Charts-NOTICE.txt)
and [Apache 2.0 license](docs/licenses/Lightweight-Charts-LICENSE.txt) are included. The chart retains
the TradingView link. [TradingView](https://www.tradingview.com/) supplies the library, not the quotes.

## Navigation icons

Selected inline paths in the [navigation template](app/templates/_nav.html) come from
[Lucide](https://lucide.dev/). See the [Lucide and Feather license text](docs/licenses/Lucide-LICENSE.txt).

## Other materials

Python dependencies are installed separately. Their own licenses apply. The screenshots document
the running interface. Market data, third-party headlines, snippets, names and marks belong to their
respective providers or owners. No redistribution rights to underlying data are granted here.
