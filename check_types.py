import collections, fetchers as f
for ex in ("XNYS", "XNAS", "XASE"):
    try:
        r = f._client.stock_symbols("US", ex)
    except Exception as e:
        print(ex, "error:", type(e).__name__); continue
    print(ex, len(r), collections.Counter(x.get("type") for x in r).most_common())
    print([x for x in r if x.get("symbol") in ("FHAKIX", "AAPL")])

print("Running the second block of code from here -->")

import fetchers as f
for ex in ("XNYS", "XNAS"):
    r = f._client.stock_symbols("US", ex)
    for t in ("PUBLIC", "", "ETP"):
        s = [x for x in r if x.get("type") == t][:12]
        print(ex, repr(t), [(x["symbol"], x["description"][:30]) for x in s])