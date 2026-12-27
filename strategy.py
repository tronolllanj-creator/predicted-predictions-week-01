POST_LOSS_EXPOSURE_TRIM = 0.75  # Reduce total exposure by 25% after a losing day to manage drawdown risk

def theme_of(name):
    n = name.lower()
    pairs = [
        ('cuba', 'cuba'),
        ('iran', 'iran'),
        ('russia', 'russia-ukraine'),
        ('ukraine', 'russia-ukraine'),
        ('bitcoin', 'bitcoin'),
        ('fed', 'fed'),
        ('president', 'us-politics'),
        ('election', 'us-politics'),
        ('senate', 'us-politics'),
        ('congress', 'us-politics'),
    ]
    for k, v in pairs:
        if k in n:
            return v
    words = [w for w in n.split() if len(w) > 3]
    if words:
        return 'other:' + words[0]
    return 'other:unknown'

def candidate_score(price, days_to_end, liquidity):
    if not (0.80 <= price <= 0.97):
        return 0.0
    if not (0.25 <= days_to_end <= 21.0):
        return 0.0
    if liquidity is None or liquidity < 15000:
        return 0.0
    
    s = 0.0
    if 0.86 <= price <= 0.95:
        center = 0.905
        s += 1.0 - abs(price - center) / 0.055
    else:
        s += 0.5
    
    s += max(0.0, (7.0 - days_to_end) * 0.01)
    if liquidity >= 100000:
        s += 0.1
    elif liquidity >= 50000:
        s += 0.05
        
    return s

def select_portfolio(candidates, equity, held_symbols):
    threshold = 0.80
    max_liq = 15000
    
    def score_candidate(c):
        return candidate_score(c['price'], c['days_to_end'], c['liquidity'])
        
    filtered = [c for c in candidates if score_candidate(c) > 0]
    if len(filtered) < 12:
        threshold = 0.75
        max_liq = 8000
        def score_w(c):
            if not (0.75 <= c['price'] <= 0.985):
                return 0.0
            if not (0.25 <= c['days_to_end'] <= 21.0):
                return 0.0
            if c['liquidity'] is None or c['liquidity'] < 8000:
                return 0.0
            if 0.86 <= c['price'] <= 0.95:
                center = 0.905
                s = 1.0 - abs(c['price'] - center) / 0.055
            else:
                s = 0.5
            s += max(0.0, (7.0 - c['days_to_end']) * 0.01)
            if c['liquidity'] >= 100000:
                s += 0.1
            elif c['liquidity'] >= 50000:
                s += 0.05
            return s
        filtered = [c for c in candidates if score_w(c) > 0]
    
    for c in filtered:
        c['score'] = score_candidate(c) if threshold == 0.80 else score_w(c)
        c['theme'] = theme_of(c['name'])

    filtered.sort(key=lambda x: x['score'], reverse=True)
    
    max_positions = 18
    max_per_theme = 3
    max_total_stake = 0.18 * equity
    
    selected = []
    theme_counts = {}
    total_stake = 0.0
    seen_names = set()
    
    for c in filtered:
        if len(selected) >= max_positions:
            break
        if total_stake >= max_total_stake:
            break
            
        name = c['name']
        if name in seen_names:
            continue
        
        theme = c['theme']
        if theme_counts.get(theme, 0) >= max_per_theme:
            continue
            
        score = c['score']
        scale = 1.0
        if score > 0.8:
            scale = 1.0 + (score - 0.8) * 1.25
        elif score < 0.6:
            scale = 0.7 + (score - 0.2) * 0.75
        scale = max(0.7, min(1.3, scale))
        
        stake = 0.01 * equity * scale
        if total_stake + stake > max_total_stake:
            stake = max_total_stake - total_stake
            
        if stake < 1.0:
            continue
            
        price = c['price']
        qty = round(stake / price, 2)
        if qty < 5.0:
            continue
            
        selected.append({
            'symbol': c['symbol'],
            'name': name,
            'side': c.get('side', 'yes'),
            'price': price,
            'stake_usd': stake,
            'qty': qty,
            'score': score,
            'theme': theme
        })
        
        seen_names.add(name)
        theme_counts[theme] = theme_counts.get(theme, 0) + 1
        total_stake += stake
        
    return selected

def exit_decision(entry_price, mark_price, hours_to_deadline):
    if entry_price is None or mark_price is None:
        return 'hold'
    
    if mark_price >= 0.99:
        return 'take_profit'
        
    if hours_to_deadline is not None:
        if hours_to_deadline <= 3.0 and mark_price >= 0.985:
            return 'take_profit'
            
    if mark_price <= 0.55 * entry_price:
        return 'stop'
        
    return 'hold'
