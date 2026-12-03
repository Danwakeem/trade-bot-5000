# Open decisions

Questions the founder has not decided yet. Before planning work, the executive checks this list, names the items the work depends on, and asks the founder about them. Agents recommend; they do not decide.

| Question | Blocks | Notes |
| --- | --- | --- |
| Stop-loss and take-profit distances, and each model's entry threshold | Order placement (paper) | An architect proposes them from held-out data; the founder approves. Thresholds are per model (D-0004, D-0005). |
| Replacement for the free panel model if its daily request cap is too low | The full four-model comparison | The cap's size was not verified (D-0004). |
| Alerts while the bot runs unattended (push, email or chat) | Unattended operation | Would send trading activity to a third party. |
| Always-on hosting beyond the founder's Mac | Unattended operation | Costs money; premature before an edge is shown (D-0009). |
| Paid market data (Algo Trader Plus, $99/month) | Live decisions on all-exchange quotes | Free plan chosen for now (D-0010). |
| Short selling, extended hours, crypto, more symbols | Those features | Deferred (D-0002, D-0006). |
| **Live trading** | Any live endpoint or live key | Never without an explicit founder decision. |

## Facts to verify (not decisions)

- Whether Alpaca **paper** accounts dropped the pattern-day-trader rule along with production (D-0002).
- Whether Alpaca's terms allow publishing derived metrics from its market data (D-0016).
- Whether the free Alpaca plan includes historical and real-time news, the number of headlines per symbol per day, and the delay from publication to delivery (D-0018). If news is not free, getting it becomes a spending decision.
