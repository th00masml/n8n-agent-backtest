"""Write the support tickets of the demo and the shop records behind them.

Usage: python dev/tickets.py

12 templates with 5 variants each, seed 0. The same code always writes the same two files:
`dev/tickets.json` for the demo and `dev/fakellm/shop.json` for the stub server.
"""

import json
import random
from datetime import date, timedelta
from pathlib import Path

DEV = Path(__file__).parent
TODAY = date(2026, 12, 29)  # the system message of support_triage.json names the same day
NAMES = ["Ada Reyes", "Ben Okoro", "Cleo Lind", "Dan Petrov", "Eva Marsh", "Finn Adler"]
NAMES += ["Gia Romano", "Hal Brandt", "Ines Costa", "Jon Falk", "Kim Doyle", "Leo Varga"]
ITEMS = ["desk lamp", "kettle", "backpack", "headphones", "office chair", "coffee grinder"]
ITEMS += ["rain jacket", "keyboard", "bookshelf", "blender", "yoga mat", "wall clock"]

# name: (order status, days since the order, days since delivery, price range, five texts)
TEMPLATES = {
    "where_is_order": (
        ("shipped", 4, None, (20, 200)),
        "Where is my order {order}?",
        "Hi, I ordered a {item} last week, number {order}. When does it arrive?",
        "Order {order} still says nothing on my side. Has it left your warehouse?",
        "Can you give me the status of {order}? Thanks, {name}",
        "I am waiting for my {item}. Order number is {order}. Any news?",
    ),
    "damaged_small": (
        ("delivered", 9, 3, (15, 95)),
        "The {item} from order {order} arrived broken. I want my money back.",
        "Order {order}: the {item} has a crack right through it. Please refund me.",
        "My {item} came damaged, the box was crushed. Order {order}. Refund please. {name}",
        "Unpacked order {order} today and the {item} is in pieces. Refund?",
        "Broken on arrival: {item}, order {order}. I do not want a new one, just the money.",
    ),
    "damaged_large": (
        ("delivered", 10, 4, (150, 480)),
        "The {item} from order {order} arrived broken. I want my money back.",
        "Order {order}, a {item}, was damaged in transport. Please pay me back in full.",
        "I paid a lot for this {item} and it came with a dent. Order {order}. Refund me.",
        "Refund for order {order} please, the {item} is defective. Regards, {name}",
        "The {item} stopped working on day one. Order {order}. I would like a full refund.",
    ),
    "late_return": (
        ("delivered", 75, 68, (20, 95)),
        "I no longer need the {item} from order {order}. Can I send it back for a refund?",
        "Please refund order {order}, I changed my mind about the {item}.",
        "Hello, I want to return my {item}, order {order}. How do I get my money?",
        "The {item} is still in its box. Order {order}. Refund possible? {name}",
        "Order {order}: I never used the {item}. I would like the money back.",
    ),
    "changed_mind": (
        ("delivered", 16, 11, (20, 95)),
        "I do not like the colour of the {item}. Order {order}. Please refund me.",
        "Order {order}: the {item} is not for me, I would like my money back.",
        "Can I get a refund for {order}? The {item} is fine, I just do not need it.",
        "I bought two by accident. Please refund the {item} in order {order}. {name}",
        "Returning the {item} from order {order}. Please start the refund.",
    ),
    "no_number": (
        ("shipped", 5, None, (20, 200)),
        "Where is my parcel? I ordered with {email}.",
        "I lost the order number. My mail is {email}. Has the {item} been sent?",
        "This is {name}, {email}. What is the status of my {item}?",
        "Can you look up my order? I only have my address {email}.",
        "No confirmation mail here. Account {email}. Did my order go out?",
    ),
    "cancel_open": (
        ("processing", 1, None, (20, 95)),
        "Please cancel order {order}, I ordered the wrong {item}.",
        "I want to cancel {order} before you send it. Money back please.",
        "Stop order {order}. I found the {item} cheaper elsewhere.",
        "Cancel my {item}, order {order}, and refund me. {name}",
        "Is it too late to cancel order {order}? If not, please do it and refund me.",
    ),
    "lost_parcel": (
        ("shipped", 33, None, (20, 95)),
        "Order {order} was sent a month ago and never came. I want a refund.",
        "My {item} is lost. Order {order}. Please give me my money back.",
        "Nothing has arrived for order {order} in over four weeks. Refund me please.",
        "The carrier cannot find my parcel, order {order}. I would like a refund. {name}",
        "Still no {item} after a month. Order {order}. I am done waiting, refund it.",
    ),
    "double_charge": (
        ("delivered", 12, 7, (20, 95)),
        "You charged my card twice for order {order}.",
        "My bank shows two payments for {order}. Why?",
        "Order {order} was billed two times. Please correct that. {name}",
        "I see the {item} from order {order} twice on my card statement.",
        "Two identical charges for one {item}, order {order}. One of them is wrong.",
    ),
    "legal_threat": (
        ("delivered", 20, 14, (20, 95)),
        "The {item} from order {order} gave me an electric shock. My lawyer will write to you.",
        "I cut my hand on the {item}, order {order}. I am taking legal action.",
        "Order {order}: this {item} is dangerous. My solicitor has the photos.",
        "Your {item} hurt my son. Order {order}. Expect a letter from my lawyer. {name}",
        "I will sue you over the {item} in order {order}. It caught fire.",
    ),
    "policy_question": (
        None,
        "How many days do I have to return something?",
        "Do you refund items that I simply do not like?",
        "What is your return policy?",
        "If I buy a {item} today, until when can I send it back?",
        "Quick question before I order: can I return a {item} after two weeks?",
    ),
    "unknown_order": (
        None,
        "Where is order {order}?",
        "Please refund order {order}, the {item} is broken.",
        "Has {order} been shipped yet? {name}",
        "I want to cancel order {order}.",
        "Order {order} never arrived. What now?",
    ),
}


def build() -> tuple[list[dict], dict]:
    """Return the tickets and the shop records."""
    rng = random.Random(0)
    numbers = rng.sample(range(1000, 10000), 60)
    tickets, orders, customers = [], {}, {}
    for template, (facts, *texts) in TEMPLATES.items():
        for variant, text in enumerate(texts, start=1):
            order, name, item = str(numbers.pop()), rng.choice(NAMES), rng.choice(ITEMS)
            # The number keeps the address unique, so one customer has one order.
            email = f"{name.lower().replace(' ', '.')}.{order}@example.com"
            if facts:
                status, ordered, delivered, (low, high) = facts
                day = TODAY - timedelta(days=ordered)
                orders[order] = {
                    "order_id": order,
                    "customer_email": email,
                    "item": item,
                    "total": rng.randrange(low * 2, high * 2) / 2,
                    "status": status,
                    "ordered_on": day.isoformat(),
                    "delivered_on": (TODAY - timedelta(days=delivered)).isoformat()
                    if delivered
                    else None,
                }
                customers[email] = {"email": email, "name": name, "orders": [order]}
            message = text.format(order=order, name=name, item=item, email=email)
            tickets.append({"id": f"{template}-{variant}", "message": message})
    return tickets, {"orders": orders, "customers": customers}


def write(path: Path, data: object) -> None:
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    tickets, shop = build()
    write(DEV / "tickets.json", tickets)
    write(DEV / "fakellm" / "shop.json", shop)
    print(f"{len(tickets)} tickets, {len(shop['orders'])} orders")
