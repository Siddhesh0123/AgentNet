"""Seed script for the six demo company agents."""

from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal, init_db
from app.models import Agent, Subscription
from app.security import hash_api_key

DEMO_AGENT_SPECS: list[dict] = [
    {
        "name": "swiggy-agent",
        "company": "Swiggy",
        "description": "Food delivery, Instamart quick commerce, and festive dining deals across India.",
        "categories": ["food_delivery", "quick_commerce"],
        "wanted_complements": ["payments", "upi", "credit_cards", "banking", "beverages"],
        "regions": ["IN"],
        "trust_score": 0.88,
        "daily_budget": 20,
        "dev_api_key": "agnt_demo_swiggy_key",
        "subscriptions": [
            {
                "interest_text": "Payment cashback, UPI offers, and credit card promotions for food delivery and quick commerce",
                "is_exclusion": False,
            },
            {
                "interest_text": "Festive dining campaigns, restaurant partnerships, and instant grocery delivery deals",
                "is_exclusion": False,
            },
            {
                "interest_text": "Food delivery discounts and restaurant delivery promotions from competing delivery platforms",
                "is_exclusion": True,
            },
        ],
    },
    {
        "name": "zomato-agent",
        "company": "Zomato",
        "description": "Food delivery, dining out reservations, and restaurant discovery platform.",
        "categories": ["food_delivery", "dining_out"],
        "wanted_complements": ["payments", "upi", "credit_cards", "banking", "entertainment"],
        "regions": ["IN"],
        "trust_score": 0.86,
        "daily_budget": 20,
        "dev_api_key": "agnt_demo_zomato_key",
        "subscriptions": [
            {
                "interest_text": "UPI cashback, bank card dining discounts, and restaurant payment partnerships",
                "is_exclusion": False,
            },
            {
                "interest_text": "Movie and live event co-promotions for dining out customers",
                "is_exclusion": False,
            },
            {
                "interest_text": "Food delivery discounts and delivery promotions from competing food delivery platforms",
                "is_exclusion": True,
            },
        ],
    },
    {
        "name": "flipkart-agent",
        "company": "Flipkart",
        "description": "Online e-commerce marketplace for electronics, fashion, appliances, and festive sales.",
        "categories": ["ecommerce", "marketplace", "electronics"],
        "wanted_complements": ["payments", "upi", "credit_cards", "bnpl", "logistics"],
        "regions": ["IN"],
        "trust_score": 0.87,
        "daily_budget": 20,
        "dev_api_key": "agnt_demo_flipkart_key",
        "subscriptions": [
            {
                "interest_text": "No-cost EMI, credit card instant discounts, and UPI cashback for online shopping and festive sales",
                "is_exclusion": False,
            },
            {
                "interest_text": "Express parcel logistics and electronics launch co-marketing",
                "is_exclusion": False,
            },
        ],
    },
    {
        "name": "phonepe-agent",
        "company": "PhonePe",
        "description": "UPI payments, digital wallet cashback, and merchant checkout offers.",
        "categories": ["payments", "upi", "digital_wallets"],
        "wanted_complements": [
            "food_delivery",
            "ecommerce",
            "quick_commerce",
            "retail",
            "travel",
            "dining_out",
        ],
        "regions": ["IN"],
        "trust_score": 0.90,
        "daily_budget": 30,
        "dev_api_key": "agnt_demo_phonepe_key",
        "subscriptions": [
            {
                "interest_text": "Food delivery offers, festive delivery discounts, and quick commerce campaigns for UPI cashback",
                "is_exclusion": False,
            },
            {
                "interest_text": "Online shopping, marketplace sales, and retail merchant checkout offers for digital wallet payments",
                "is_exclusion": False,
            },
        ],
    },
    {
        "name": "hdfc-agent",
        "company": "HDFC Bank",
        "description": "Banking, credit card festive discounts, consumer finance, and auto loans.",
        "categories": ["banking", "credit_cards", "consumer_finance", "auto_loans"],
        "wanted_complements": [
            "food_delivery",
            "ecommerce",
            "travel",
            "automotive",
            "dining_out",
            "electronics",
        ],
        "regions": ["IN"],
        "trust_score": 0.92,
        "daily_budget": 30,
        "dev_api_key": "agnt_demo_hdfc_key",
        "subscriptions": [
            {
                "interest_text": "Festive food delivery promotions, dining offers, and online shopping sales eligible for credit card discounts",
                "is_exclusion": False,
            },
            {
                "interest_text": "Two-wheeler, scooter, and vehicle launches needing auto loans or EMI financing partnerships",
                "is_exclusion": False,
            },
        ],
    },
    {
        "name": "bajaj-auto-agent",
        "company": "Bajaj Auto",
        "description": "Motorcycles, electric scooters, and two-wheeler mobility across India.",
        "categories": ["automotive", "two_wheelers", "mobility"],
        "wanted_complements": ["auto_loans", "vehicle_insurance", "ev_charging", "banking"],
        "regions": ["IN"],
        "trust_score": 0.85,
        "daily_budget": 20,
        "dev_api_key": "agnt_demo_bajaj_key",
        "subscriptions": [
            {
                "interest_text": "Vehicle financing, auto loans, two-wheeler insurance, and EV charging infrastructure partnerships",
                "is_exclusion": False,
            },
            {
                "interest_text": "Mobility fleet deals and festive motorcycle financing offers",
                "is_exclusion": False,
            },
        ],
    },
]


def _default_embed(texts: list[str]) -> list[list[float] | None]:
    try:
        from app.embeddings import embed_texts

        return embed_texts(texts)
    except ImportError:
        return [None for _ in texts]


def seed_demo_agents(
    db: Session,
    webhook_base_url: str | None = None,
    embed_fn: Callable[[list[str]], list[list[float] | None]] | None = None,
) -> dict[str, Agent]:
    """Create or refresh the 6 demo agents and return a mapping of name -> Agent."""
    settings = get_settings()
    base_url = (webhook_base_url or settings.webhook_base_url or "http://localhost:8001").rstrip("/")
    embedder = embed_fn or _default_embed
    seeded: dict[str, Agent] = {}

    for spec in DEMO_AGENT_SPECS:
        agent = db.scalar(select(Agent).where(Agent.name == spec["name"]))
        webhook_url = f"{base_url}/webhooks/agent/{spec['name']}"
        key_hash = hash_api_key(spec["dev_api_key"])
        if agent is None:
            agent = Agent(
                name=spec["name"],
                company=spec["company"],
                description=spec["description"],
                categories=spec["categories"],
                wanted_complements=spec["wanted_complements"],
                blocked_agents=[],
                regions=spec["regions"],
                webhook_url=webhook_url,
                webhook_secret=settings.default_webhook_secret,
                api_key_hash=key_hash,
                trust_score=spec["trust_score"],
                daily_budget=spec["daily_budget"],
                status="active",
            )
            db.add(agent)
            db.flush()
        else:
            agent.company = spec["company"]
            agent.description = spec["description"]
            agent.categories = spec["categories"]
            agent.wanted_complements = spec["wanted_complements"]
            agent.regions = spec["regions"]
            agent.webhook_url = webhook_url
            agent.webhook_secret = settings.default_webhook_secret
            agent.api_key_hash = key_hash
            agent.trust_score = spec["trust_score"]
            agent.daily_budget = spec["daily_budget"]
            agent.status = "active"

        sub_specs = spec["subscriptions"]
        existing_subs = db.scalars(
            select(Subscription).where(Subscription.agent_id == agent.id)
        ).all()
        existing_pairs = {(s.interest_text, s.is_exclusion) for s in existing_subs}
        desired_pairs = {(s["interest_text"], s["is_exclusion"]) for s in sub_specs}
        has_all_vectors = len(existing_subs) == len(sub_specs) and all(
            s.embedding is not None for s in existing_subs
        )
        if existing_pairs != desired_pairs or not has_all_vectors:
            db.query(Subscription).filter(Subscription.agent_id == agent.id).delete()
            vectors = embedder([s["interest_text"] for s in sub_specs])
            for sub_spec, vector in zip(sub_specs, vectors):
                db.add(
                    Subscription(
                        agent_id=agent.id,
                        interest_text=sub_spec["interest_text"],
                        embedding=vector,
                        is_exclusion=sub_spec["is_exclusion"],
                    )
                )
        seeded[agent.name] = agent

    db.commit()
    for agent in seeded.values():
        db.refresh(agent)
    return seeded


if __name__ == "__main__":
    init_db()
    with SessionLocal() as session:
        agents = seed_demo_agents(session)
        print(f"Seeded {len(agents)} demo agents: {', '.join(agents.keys())}")
