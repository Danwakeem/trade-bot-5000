# T-0008 experiment: data feasibility for a second study

- `probe.py` selects the candidate universes by fixed rules and measures news, IEX bar density and IEX/SIP quote freshness and spread on pre-window dates only (on or before 2026-11-13). It reads no returns or outcomes and writes only counts and summary statistics.
- `summary.json` is the output of the 2026-12-04 run (200 Alpaca calls, all HTTP 200).
- `index_news.json` is the output of `probe.py index-news` (2026-12-04, 33 calls, all HTTP 200): index-wide news bars across the 387 eligible names on full ET days 2026-11-02 to 11-13, counted per (article, symbol) pair.

## Reproduce

```bash
dir="$TMPDIR/trade-bot-5000/T-0008/repro"; mkdir -p "$dir"
# S&P 400 constituents as of Wikipedia revision 1385144038 (2026-11-12T02:50:20Z)
curl -sS -A research-client -o "$dir/sp400.html" 'https://en.wikipedia.org/w/index.php?oldid=1385144038'
python3 -I - "$dir" <<'EOF'
import html, re, sys
d = sys.argv[1]; s = open(f"{d}/sp400.html", encoding="utf-8").read()
i = s.find('id="constituents"'); t = s[s.rfind("<table", 0, i):]; t = t[: t.find("</table>")]
rows = re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S)
syms = [html.unescape(re.sub("<[^>]+>", "", re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)[0])).strip() for r in rows[1:] if "<td" in r]
open(f"{d}/sp400_asof.txt", "w").write("\n".join(syms) + "\n")
EOF
shasum -a 256 "$dir/sp400_asof.txt"   # expect 24bda36cfb50209479678e9081f8418fb72fccfbd61515b153b493fcc626cae6
scripts/with-keys python3 -I experiments/T-0008/probe.py "$dir/sp400_asof.txt" "$dir"
scripts/with-keys python3 -I experiments/T-0008/probe.py index-news "$dir/sp400_asof.txt" "$dir"
```

It takes about 15 minutes at 14 calls per minute. Clean up afterwards with `chmod -R u+rwx "$dir" && rm -rf "$dir"`.
