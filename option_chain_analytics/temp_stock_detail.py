import json

tickers = ['NVDA', 'TSLA', 'MSFT', 'AAPL', 'AMZN', 'GOOGL', 'AMD', 'AVGO', 'MU', 'GOOG']
for t in tickers:
    try:
        with open(f'cache/{t}_20260625.json', 'r', encoding='utf-8') as f:
            data = json.load(f)
        contracts = data.get('contracts', [])
        spot = data.get('spot_price', 0)
        calls = [c for c in contracts if c.get('cp') in ('call', 'C')]
        puts = [c for c in contracts if c.get('cp') in ('put', 'P')]
        
        top_call = max(calls, key=lambda c: c.get('volume', 0) or 0) if calls else None
        top_put = max(puts, key=lambda p: p.get('volume', 0) or 0) if puts else None
        
        cv = sum(c.get('volume', 0) or 0 for c in calls)
        pv = sum(p.get('volume', 0) or 0 for p in puts)
        
        line = f"{t}: Spot={spot}, CallVol={cv:,}, PutVol={pv:,}"
        if top_call:
            line += f", TopCall=({top_call['strike']},{top_call.get('volume',0):,})"
        if top_put:
            line += f", TopPut=({top_put['strike']},{top_put.get('volume',0):,})"
        print(line)
    except Exception as e:
        print(f"{t}: Error - {e}")
