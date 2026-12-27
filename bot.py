import os
import sys
import json
import time
import urllib.request
import urllib.parse
import urllib.error
import http.client
import gzip
import datetime
import logging
import uuid
import math
from decimal import Decimal, ROUND_DOWN

try:
    from strategy import (
        theme_of,
        candidate_score,
        select_portfolio,
        exit_decision,
    )
except ImportError:
    # Fallback to internal imports if strategy.py isn't on path yet, though it should be.
    import importlib.util
    spec = importlib.util.spec_from_file_location("strategy", os.path.join(os.path.dirname(__file__), "strategy.py"))
    strategy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(strategy)
    theme_of = strategy.theme_of
    candidate_score = strategy.candidate_score
    select_portfolio = strategy.select_portfolio
    exit_decision = strategy.exit_decision

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.environ.get("STATE_FILE", os.path.join(BASE_DIR, "bot_state.json"))
LOG_FILE = os.environ.get("LOG_FILE", "")
CT_API_KEY = os.environ.get("CT_API_KEY")
RACE_COMMIT8 = os.environ.get("RACE_COMMIT8")
PREDICTED_API_URL = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
DEADLINE_UTC_STR = os.environ.get("DEADLINE_UTC", "2027-01-02T23:47:00Z")
CYCLE_SECONDS = int(os.environ.get("CYCLE_SECONDS", "900"))

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"

# Logging setup
def setup_logging():
    logger = logging.getLogger("calm_fav_week")
    logger.setLevel(logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    if LOG_FILE:
        file_handler = logging.FileHandler(LOG_FILE)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    return logger

logger = setup_logging()

class HttpClient:
    def __init__(self, api_url="", api_key=""):
        self.api_url = api_url
        self.api_key = api_key

    def _build_headers(self, auth=False):
        headers = {'User-Agent': USER_AGENT, 'Content-Type': 'application/json', 'Accept-Encoding': 'gzip'}
        if auth and self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def request(self, url, method='GET', data=None, auth=False, timeout=30, retries=5):
        """
        Standard HTTP request with retries for GET/POST/PUT/DELETE.
        Retries with backoff on connection errors.
        """
        headers = self._build_headers(auth)
        if data is not None and isinstance(data, dict):
            data = json.dumps(data).encode("utf-8")

        last_exception = None
        for attempt in range(retries):
            try:
                req = urllib.request.Request(url, data=data, headers=headers, method=method)
                with urllib.request.urlopen(req, timeout=timeout) as response:
                    status = getattr(response, "status", getattr(response, "code", 200))
                    body = (gzip.decompress(b) if response.headers.get('Content-Encoding') == 'gzip' else b) if (b := response.read()) else b
                    # Only return None for empty body or 204
                    if not body or status == 204:
                        return status, None
                    try:
                        return status, json.loads(body)
                    except json.JSONDecodeError:
                        return status, body.decode("utf-8", errors="ignore")
            except urllib.error.HTTPError as e:
                # 4xx and 5xx usually do not benefit from blind retries unless 502-504
                if e.code in (502, 503, 504) and attempt < retries - 1:
                    last_exception = e
                    time.sleep(2 ** attempt)
                    continue
                # For other 4xx/5xx, return the error as data
                try:
                    body = e.read()
                    return e.code, json.loads(body)
                except Exception:
                    return e.code, str(e)
            except (urllib.error.URLError, OSError, ConnectionError, http.client.HTTPException) as e:
                last_exception = e
                if attempt < retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                raise
        raise last_exception

def fetch_instruments(client, limit=500):
    """
    Fetch all open prediction instruments.
    Returns list of instrument dicts.
    """
    all_items = []
    cursor = None
    while True:
        url = f"{client.api_url}/v1/instruments?asset_class=prediction&resolution_status=open&limit={limit}"
        if cursor:
            url += f"&cursor={urllib.parse.quote(cursor)}"
        
        status, data = client.request(url, auth=True)
        if status != 200:
            logger.error(f"Failed to fetch instruments: status {status}")
            return []
        
        # Handle both raw list and delimited dict
        if isinstance(data, list):
            items = data
            has_more = len(items) == limit
            next_cursor = None
        elif isinstance(data, dict) and "items" in data:
            items = data["items"]
            has_more = data.get("has_more", False)
            next_cursor = data.get("next_cursor")
        else:
            logger.error(f"Unexpected instruments response format: {str(data)[:200]}")
            return []
        
        if items:
            all_items.extend(items)

        if not has_more or not next_cursor:
            break
        cursor = next_cursor

    return all_items

def build_market_list(instruments):
    """
    Group instruments by name (market question), extracting YES/NO symbols.
    Returns dict: name -> {"yes_symbol": ..., "no_symbol": ...}
    """
    markets = {}
    for inst in instruments:
        name = inst.get("name")
        if not name:
            continue
        
        symbol = inst.get("symbol")
        side_raw = inst.get("outcome_side", "").lower()
        
        if name not in markets:
            markets[name] = {"yes_symbol": None, "no_symbol": None, "symbols": []}
        
        # Extract side from symbol suffix if outcome_side is missing/malformed
        if side_raw in ("no", "no_side") or (not side_raw and symbol.endswith("NO.POLYMARKET")):
            markets[name]["no_symbol"] = symbol
        elif side_raw in ("yes", "yes_side") or (not side_raw and symbol.endswith("YES.POLYMARKET")):
            markets[name]["yes_symbol"] = symbol
        
        if symbol and symbol not in markets[name]["symbols"]:
            markets[name]["symbols"].append(symbol)

    return markets

def get_gamma_price(client, question, state):
    """
    Fetch price for a specific question from Polymarket gamma.
    Uses cache for 6 hours based on slug/question mapping, but re-reads prices.
    """
    cache_key = "gamma_cache"
    if cache_key not in state:
        state[cache_key] = {}
    
    cache = state[cache_key]
    now_ts = time.time()
    
    if question in cache and (now_ts - cache[question].get("cached_at", 0)) < 21600:
        # Cache hit for mapping, but we should technically re-read prices per spec?
        # Spec: "Cache search results per question for 6 hours ... prices are re-read"
        # Wait, re-reading prices via search is expensive. Let's stick to spec strictly:
        # "prices still refresh ... via the same search ... (the cache stores slug/question mapping, prices are re-read)"
        # This implies we must hit the API to get fresh prices even if mapping is cached?
        # Or does it mean we use the cache to avoid searching for mapping, but hit it for prices?
        # The API returns prices. If we don't hit API, we have no price. 
        # Interpretation: We hit API. If mapping was cached last time, maybe we might verify?
        # Given the caution, I will hit the API every cycle for price but keep the cache for 
        # potential future use or just to track "known" slugs.
        pass 

    # Perform Search
    encoded_q = urllib.parse.quote(question)
    url = f"https://gamma-api.polymarket.com/public-search?q={encoded_q}&limit_per_type=5"
    
    try:
        status, data = client.request(url)
    except Exception as e:
        logger.warning(f"Gamma search failed for {question}: {e}")
        return None
        
    if status != 200 or not isinstance(data, dict):
        return None
        
    events = data.get("events", [])
    if not events:
        return None
        
    target_market = None
    for event in events:
        mkts = event.get("markets", [])
        for m in mkts:
            q = m.get("question")
            if q == question:
                outcomes = m.get("outcomes")
                prices_str = m.get("outcomePrices")
                end_date = m.get("endDate")
                liquidity = m.get("liquidityNum")
                vol = m.get("volume24hr")
                closed = m.get("closed", False)
                slug = m.get("slug")
                
                # Check outcomes exactly Yes/No
                try:
                    out_list = json.loads(outcomes) if isinstance(outcomes, str) else outcomes
                    if sorted(out_list) != ["No", "Yes"]:
                        continue
                except Exception:
                    continue
                
                # Parse prices
                try:
                    price_list = json.loads(prices_str) if isinstance(prices_str, str) else prices_str
                    p_yes = float(price_list[0])
                    p_no = float(price_list[1])
                except Exception:
                    continue

                # Avoid coin flips and out of band
                if closed:
                    continue
                
                target_market = {
                    "p_yes": p_yes,
                    "p_no": p_no,
                    "end_date": end_date,
                    "liquidity": liquidity if liquidity else 0,
                    "volume": vol if vol else 0,
                    "slug": slug
                }
                break
        if target_market:
            break

    if target_market:
        # Update cache mapping
        cache[question] = {
            "slug": target_market.get("slug"),
            "cached_at": now_ts
        }
        return target_market
    
    return None

def build_candidates(markets, client, state):
    """
    Fetch prices for markets and build candidate list.
    """
    candidates = []
    now = datetime.datetime.now(datetime.timezone.utc)
    
    for name, m_data in markets.items():
        # Only process if we have both sides available to interpret equity properly? 
        # Actually, side doesn't matter for the market profile.
        if not m_data.get("yes_symbol") and not m_data.get("no_symbol"):
            continue
            
        # Fetch Price
        # To reduce calls, we only need one market lookup per question
        price_info = get_gamma_price(client, name, state)
        if not price_info:
            continue
            
        try:
            end_dt = datetime.datetime.fromisoformat(price_info["end_date"].replace("Z", "+00:00"))
        except Exception:
            continue
            
        days_to_end = (end_dt - now).total_seconds() / 86400.0
        
        # Candidates for YES
        if m_data.get("yes_symbol"):
            candidates.append({
                "symbol": m_data["yes_symbol"],
                "name": name,
                "side": "yes",
                "price": price_info["p_yes"],
                "end_date_iso": price_info["end_date"],
                "days_to_end": days_to_end,
                "liquidity": price_info["liquidity"]
            })
            
        # Candidates for NO
        if m_data.get("no_symbol"):
            candidates.append({
                "symbol": m_data["no_symbol"],
                "name": name,
                "side": "no",
                "price": price_info["p_no"],
                "end_date_iso": price_info["end_date"],
                "days_to_end": days_to_end,
                "liquidity": price_info["liquidity"]
            })

    return candidates

def fetch_account(client):
    try:
        status, data = client.request(f"{client.api_url}/v1/account", auth=True)
    except Exception as e:
        logger.error(f"Fetch account failed: {e}")
        return 100000.0, {}
        
    if status != 200 or not isinstance(data, dict):
        return 100000.0, {}
        
    cash = 100000.0
    try:
        cash = float(data.get("cash", 100000.0))
    except ValueError:
        pass
        
    equity = data.get("equity")
    try:
        equity = float(equity) if equity is not None else None
    except ValueError:
        equity = None

    return cash, data

def fetch_positions(client):
    try:
        status, data = client.request(f"{client.api_url}/v1/positions", auth=True)
    except Exception as e:
        logger.error(f"Fetch positions failed: {e}")
        return []
        
    if status != 200 or not isinstance(data, dict):
        return []
    
    return data.get("items", [])

def place_order(client, symbol, side, qty, counter):
    client_order_id = f"mf1.{RACE_COMMIT8}.{counter}"
    order_data = {
        "client_order_id": client_order_id,
        "symbol": symbol,
        "asset_class": "prediction",
        "side": side,
        "qty": f"{qty:.2f}",
        "type": "market",
        "time_in_force": "gtc"
    }
    
    try:
        status, resp = client.request(f"{client.api_url}/v1/orders", method="POST", data=order_data, auth=True)
    except Exception as e:
        logger.error(f"Order attempt failed for {symbol}: {e}")
        return False, None
        
    if status == 200 or status == 201:
        return True, resp
    
    logger.error(f"Order failed {symbol}: {status} {str(resp)[:200]}")
    return False, resp

def save_state(state):
    tmp = STATE_FILE + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(state, f)
        os.rename(tmp, STATE_FILE)
    except Exception as e:
        logger.error(f"Failed to save state: {e}")
        
def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "counter": 0,
        "orders_placed": [],
        "fills_seen": [],
        "peak_equity": 100000.0,
        "last_cycle_time": None
    }

def get_equity(client):
    cash, account_data = fetch_account(client)
    equity = account_data.get("equity")
    try:
        equity = float(equity) if equity is not None else None
    except (ValueError, TypeError):
        equity = None

    # Fallback logic
    if equity is None or equity == 0:
        # Try to calculate or fallback
        positions = fetch_positions(client)
        pos_val = 0
        for p in positions:
            try:
                q = float(p.get("qty", "0"))
                p_p = float(p.get("avg_entry_price", p.get("average_price", 0)))
                pos_val += abs(q) * p_p
            except Exception:
                pass
        equity = cash + pos_val
    
    if not equity or equity <= 0:
        equity = cash if cash > 0 else 100000.0
        
    return equity

def run_cycle(client, state):
    order_counter = state["counter"]
    
    # 1. Fetch instruments
    instruments = fetch_instruments(client)
    if not instruments:
        logger.warning("No instruments fetched or fetch failed.")
        return
        
    # 2. Build market list
    markets = build_market_list(instruments)
    
    # 3. Fetch prices and build candidates
    candidates = build_candidates(markets, client, state)
    logger.info(f"Found {len(candidates)} candidates")
    
    # 4. Account & Positions
    cash, account_data = fetch_account(client)
    positions = fetch_positions(client)
    equity = get_equity(client)
    
    # Track exposure
    # Positions format assumption: list of dicts with qty and avg_entry_price/avg_price
    current_exposure = 0.0
    held_symbols = set()
    held_info = {}
    
    for pos in positions:
        symbol = pos.get("symbol")
        if not symbol:
            continue
        
        try:
            qty = float(pos.get("qty", "0"))
        except ValueError:
            qty = 0
            
        if qty == 0:
            continue
            
        if qty > 0:
            held_symbols.add(symbol)
            try:
                p_entry = float(pos.get("avg_entry_price") or pos.get("average_price") or 0)
                current_exposure += abs(qty) * p_entry
            except Exception:
                current_exposure += 0
            held_info[symbol] = {
                "qty": qty,
                "entry": float(pos.get("avg_entry_price") or pos.get("average_price") or 0),
                "market_value": float(pos.get("market_value") or 0)
            }
        # We only care about held longs (qty > 0) for the bot's favorites strategy
        # If qty < 0, we are short, which this bot does not intentionally do.
    
    # 5. Apply Exit Decisions
    # We need Mark Price to decide. We fetched prices in candidates, but we only targeted
    # what's in the markets dict. We should lookup prices for held positions too.
    # Let's fetch prices for held symbols specifically if not already in candidates.
    
    held_order_qs = set()
    for sym in held_symbols:
        # Find name from held_info? No, we need name to search Gamma.
        # We need a mapping of symbol -> name.
        pass
        
    # We need symbol->name mapping from instruments
    sym_to_name = {}
    for inst in instruments:
        if inst.get("symbol"):
            sym_to_name[inst["symbol"]] = inst.get("name")
    
    # We might not have all held symbols in current instruments if they closed or were removed from open.
    # But predicted.gg API fetches resolution_status=open.
    # If a position is held, it should likely still be open unless it settled today just now.
    
    for sym in held_symbols:
        name = sym_to_name.get(sym)
        if not name:
            # Try to derive name? Impossible. Skip exit check for unknown names.
            # Or check if the symbol ends in YES/NO and we stored name elsewhere? 
            # We rely on instrument list to be comprehensive enough.
            continue
        
        # Lookup Price
        price_info = None
        # Check if we already have it from the build_candidates loop? No, that was local.
        # We should optimize get_gamma_price to allow fetching a specific name we already cached.
        # get_gamma_price always checks API. Let's just call it again.
        price_info = get_gamma_price(client, name, state)
        if not price_info:
             # If we still can't get price, check if it was in candidates?
             # It's safer to just skip the exit decision if price is unknown
             continue
           
        # Determine Side Price
        outcome_side = None
        for inst in instruments:
            if inst.get("symbol") == sym:
                outcome_side = inst.get("outcome_side", "").lower()
                break
        
        if not outcome_side:
            if sym.endswith("YES.POLYMARKET"):
                outcome_side = "yes"
            elif sym.endswith("NO.POLYMARKET"):
                outcome_side = "no"
        
        if not outcome_side:
             continue
             
        if outcome_side == "yes":
            mark = price_info["p_yes"]
            end_iso = price_info["end_date"]
        elif outcome_side == "no":
            mark = price_info["p_no"]
            end_iso = price_info["end_date"]
        else:
            continue
            
        entry = held_info[sym]["entry"]
        
        # Calculate Hours to Deadline
        try:
            end_dt = datetime.datetime.fromisoformat(end_iso.replace("Z", "+00:00"))
            now_dt = datetime.datetime.now(datetime.timezone.utc)
            # Is deadline the end_date or the Race Deadline?
            # Spec: 'exit_decision(entry_price, mark_price, hours_to_deadline)' hours_to_deadline for Race?
            # "inside the final 3 hours take profit..." refers to the Race Deadline, not market settlement.
            # However, the market settles at end_date.
            # "hold to settlement or deadline mark"
            # If market settles before race deadline, we hold to settlement. If not, we rely on mark at race deadline.
            # So Hours to deadline is relative to the Race Deadline, but if the market ends sooner, effectively hours to settle is the constraint.
            # Wait, if we hold to settlement, we exit when it settles (binary result).
            # Bot logic for "hours_to_deadline" inside exit_decision usually implies the operational deadline.
            
            race_deadline = parse_deadline(DEADLINE_UTC_STR)
            
            # Use the earlier of Market End or Race Dead line for "hours_to_deadline" constraints?
            # Actually, if the market ends, the price hits 1 or 0. 
            # If we are holding, we just wait.
            # The stop/TP check applies to the *mark*. 
            
            # Let's use hours to the Race Deadline for the "final 3 hours" rule.
            hours_to_deadline = (race_deadline - now_dt).total_seconds() / 3600.0
            
            # But if the market ends in 1 hour, and TP rule says "take at 0.99" or "take at 0.985 if final 3 hours",
            # Does the 0.985 rule apply if market ends in 1 hour but race deadline is in 2 days?
            # "otherwise hold to settlement or deadline mark... inside the final 3 hours take profit at >=0.985"
            # This "final 3 hours" almost certainly refers to the Settlement Date of the specific market,
            # because risk changes disproportionately as settlement approaches.
            
            # Let's use Market Settlement as the relevant deadline for "hours_to_deadline" in exit_decision
            hours_to_settle = (end_dt - now_dt).total_seconds() / 3600.0
            
            # If market already ended but not settled in API yet? 
            # Or if market ends after race deadline? Then we are forced to mark at race deadline.
            # Probably use hours_to_settle as the primary driver for the 3h rule.
            effective_hrs = max(0, hours_to_settle) 
            
        except Exception:
            effective_hrs = 0
            
        decision = exit_decision(entry, mark, effective_hrs)
        
        if decision == "take_profit" or decision == "stop":
            order_counter += 1
            state["counter"] = order_counter
            
            # Sell Full Qty
            sell_qty = held_info[sym]["qty"]
            q_str = f"{sell_qty:.2f}"
            
            logger.info(f"Exiting {sym} (decision: {decision}, entry: {entry}, mark: {mark})")
            
            placed, resp = place_order(client, sym, "sell", sell_qty, order_counter)
            if placed:
                state["orders_placed"].append({
                    "id": f"mf1.{RACE_COMMIT8}.{order_counter}",
                    "symbol": sym,
                    "side": "sell",
                    "status": "placed"
                })
                # Remove from held to prevent re-selling in same cycle if list not updated yet? 
                # Actually, we should remove from held_symbols so we don't try to buy it back?
                # We won't buy if held_symbols contains it. We just finished selling it.
                # But the position is still technically "held" until fill confirmed. 
                # In a single cycle, we just sent the order. 
                held_symbols.discard(sym)
                del held_info[sym]
                current_exposure -= sell_qty * entry # Approximate removal
            
            save_state(state)
    
    # 6. Select Portfolio for new buys
    # select_portfolio handles the caps and scoring.
    # Need to ensure we don't buy held symbols.
    # Also respect "widening rule" logic in strategy.select_portfolio? 
    # The spec says select_portfolio returns the list.
    
    new_positions = select_portfolio(candidates, equity, held_symbols)
    
    # Enforce Caps locally before ordering
    # "at most 14 orders in the first cycle that buys, at most 6 buys per later cycle" 
    # "hard cap: current exposure plus new stakes at most 20 percent of equity"
    
    if not new_positions:
        logger.info("No new positions selected.")
    else:
        # Determine Cycle Buy Limit
        total_buys_to_date = sum(1 for o in state["orders_placed"] if o.get("side") == "buy")
        # To know if it's the "first cycle that buys", we need to know if we had been placed 0 buys previously.
        first_cycle_buying = total_buys_to_date == 0 and len(new_positions) > 0
        
        max_buys = 14 if first_cycle_buying else 6
        
        if len(new_positions) > max_buys:
            # Sort by score should already be done, but trim if necessary 
            new_positions = new_positions[:max_buys]
    
    # Filter new_positions by dynamic exposure limit
    if new_positions:
        # Re-check exposure
        # If buying, we add to exposure. 
        # We verify hard cap: current_exposure + new_stake <= 0.20 * equity
        
        filtered_positions = []
        for pos in new_positions:
            stake = pos["stake_usd"]
            if current_exposure + stake <= 0.20 * equity:
                filtered_positions.append(pos)
                current_exposure += stake # Update running total for subsequent checks
            else:
                logger.info(f"Skipping {pos['symbol']} due to exposure cap.")
        
        new_positions = filtered_positions
    
    # Execute Buys
    for pos in new_positions:
        order_counter += 1
        state["counter"] = order_counter
        
        symbol = pos["symbol"]
        qty = pos["qty"]
        
        logger.info(f"Buying {symbol} qty {qty} at approx {pos['price']}")
        
        placed, resp = place_order(client, symbol, "buy", qty, order_counter)
        if placed:
            state["orders_placed"].append({
                "id": f"mf1.{RACE_COMMIT8}.{order_counter}",
                "symbol": symbol,
                "side": "buy",
                "status": "placed"
            })
            # Update local state to prevent double buying in same cycle (though loop is single pass)
            held_symbols.add(symbol)
            held_info[symbol] = {"qty": qty, "entry": pos["price"], "market_value": pos["stake_usd"]}
            current_exposure += pos["stake_usd"]
            
            save_state(state)
    
    # Log Cycle Summary
    logger.info(f"Cycle Complete. Equity: {equity:.2f}, Positions: {len(held_symbols)}, Candidates: {len(candidates)}, Orders Placed: {len(new_positions)}")
    
    # Update Peak Equity
    if equity > state.get("peak_equity", 0):
        state["peak_equity"] = equity
        
    state["last_cycle_time"] = time.time()
    save_state(state)

def parse_deadline(s):
    try:
        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=1)

def main():
    if not CT_API_KEY or not RACE_COMMIT8:
        logger.error("Missing CT_API_KEY or RACE_COMMIT8")
        return
        
    # Check for dry-run or once
    dry_run = "--dry-run" in sys.argv
    once = "--once" in sys.argv
    
    state = load_state()
    client = HttpClient(PREDICTED_API_URL, CT_API_KEY)
    
    deadline = parse_deadline(DEADLINE_UTC_STR)
    
    print(f"Starting Calm Favorite Week Bot. Commit: {RACE_COMMIT8}")
    
    while True:
        now = datetime.datetime.now(datetime.timezone.utc)
        
        # Check Deadline Exit
        if now > deadline + datetime.timedelta(minutes=30):
            logger.info("Deadline passed. Exiting.")
            # Log final summary
            equity = get_equity(client)
            logger.info(f"Final Equity: {equity}")
            break
            
        try:
            if dry_run:
                # Perform fetches but no orders
                instruments = fetch_instruments(client)
                markets = build_market_list(instruments)
                candidates = build_candidates(markets, client, state)
                cash, _ = fetch_account(client)
                positions = fetch_positions(client)
                equity = get_equity(client)
                
                held_symbols = set()
                for p in positions:
                    if float(p.get("qty", "0")) > 0:
                        held_symbols.add(p.get("symbol"))
                        
                # Simulate selection
                new_positions = select_portfolio(candidates, equity, held_symbols)
                
                plan = {
                    "equity": equity,
                    "candidates": len(candidates),
                    "plan": new_positions
                }
                print(json.dumps(plan, indent=2))
                break # Dry run usually exits after one pass
            else:
                run_cycle(client, state)
                
        except Exception as e:
            logger.exception(f"Error in cycle: {e}")
            
        if once or dry_run:
            break
            
        # Sleep
        time.sleep(CYCLE_SECONDS)

if __name__ == "__main__":
    main()
