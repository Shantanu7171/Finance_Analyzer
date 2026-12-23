import re


def compile_keyword_pattern(keywords):
    """
    Compile a case-insensitive regex that matches whole words/phrases only.
    Uses (?<!\\w) / (?!\\w) so punctuation/space phrases like "d-mart" or "act fibernet"
    match cleanly without substring false positives (e.g. "vi" in "Vivek", "bar" in "Barber").
    """
    escaped = sorted((re.escape(k.strip()) for k in keywords if k.strip()), key=len, reverse=True)
    return re.compile(r'(?<!\w)(?:' + '|'.join(escaped) + r')(?!\w)', re.IGNORECASE)


CATEGORY_KEYWORDS = {
    'food': (
        'swiggy', 'zomato', 'mcdonald', 'mcdonalds', 'burger', 'pizza', 'dominos',
        'kfc', 'starbucks', 'subway', 'restaurant', 'cafe', 'coffee', 'dining',
        'grocery', 'groceries', 'supermarket', 'blinkit', 'zepto', 'instamart',
        'bigbasket', 'dmart', 'd-mart', 'bakery', 'bake', 'bar', 'pub',
        'brewery', 'tea', 'chai', 'haldiram', 'bikanervala', 'foods', 'food',
        'eats', 'meal',
    ),
    'transport': (
        'uber', 'ola', 'rapido', 'cab', 'taxi', 'driver', 'auto', 'metro',
        'irctc', 'train', 'railway', 'bus', 'redbus', 'petrol', 'diesel',
        'fuel', 'cng', 'hpcl', 'bpcl', 'iocl', 'indian oil', 'shell',
        'toll', 'fastag', 'parking', 'flight', 'airline', 'indigo',
        'vistara', 'air india', 'transit', 'gas station',
    ),
    'bills': (
        'electricity', 'electric bill', 'power bill', 'bescom', 'msedcl', 'mseb',
        'tneb', 'uppcl', 'cesc', 'water bill', 'lpg', 'indane', 'bharat gas',
        'hp gas', 'piped gas', 'internet', 'broadband', 'wifi', 'airtel', 'jio',
        'vodafone', 'vi', 'bsnl', 'act fibernet', 'hathway', 'recharge',
        'dth', 'tata play', 'dish tv', 'rent', 'maintenance', 'society',
        'insurance', 'lic', 'premium', 'loan', 'emi', 'credit card',
        'billdesk', 'cred', 'utility', 'bill', 'tax',
    ),
    'entertainment': (
        'netflix', 'prime', 'spotify', 'youtube', 'hotstar', 'disney',
        'apple music', 'gaana', 'wynk', 'sonyliv', 'zee5', 'cinema',
        'pvr', 'inox', 'cinepolis', 'movie', 'bookmyshow', 'ticket',
        'event', 'concert', 'playstation', 'psn', 'steam', 'xbox',
        'nintendo', 'game', 'gaming', 'pubg', 'bgmi', 'twitch',
    ),
    'shopping': (
        'amazon', 'flipkart', 'myntra', 'ajio', 'meesho', 'nykaa', 'zudio',
        'westside', 'h&m', 'zara', 'reliance digital', 'croma', 'vijay sales',
        'ikea', 'decathlon', 'mall', 'mart', 'store', 'shop', 'shopping',
        'retail', 'electronics', 'apparel', 'fashion', 'footwear', 'clothing',
    ),
}

_COMPILED_CATEGORY_PATTERNS = [
    (category, compile_keyword_pattern(keywords))
    for category, keywords in CATEGORY_KEYWORDS.items()
]


def categorize_expense(description):
    """Categorize an expense narration using whole-word matching; defaults to 'other'."""
    desc = (description or '').strip()
    if not desc:
        return 'other'

    for category, pattern in _COMPILED_CATEGORY_PATTERNS:
        if pattern.search(desc):
            return category

    return 'other'
