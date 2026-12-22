import json
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
with urllib.request.urlopen("http://127.0.0.1:8000/api/state") as res:
    raw = json.loads(res.read().decode())

desks = raw.get("desks") or {"byma": raw}
for desk_id, data in desks.items():
    trades = data.get("trades", [])
    k = data.get("kpis", {})
    print(f"\n=== {desk_id.upper()} ({data.get('desk_name', desk_id)}) | State: {data.get('state')} | Equity: {k.get('equity')} | Day PnL: {k.get('day_pnl')} ===")
    print(f"Session Trades: {len(trades)}")
    reasons = {}
    for t in trades:
        r = t["reason"]
        reasons[r] = reasons.get(r, 0) + 1
        print(f"  {t['symbol']:<6} | Qty:{t['quantity']:>4} | In:{t['entry_price']:>9.2f} | Out:{t['exit_price']:>9.2f} | Held:{t['held_minutes']:>2}m | Gross:{t['gross_pnl']:>8.1f} | Fees:{t['fees']:>7.1f} | Net:{t['net_pnl']:>8.1f} | Reason: {r}")
    print("Exit summary:", reasons)
