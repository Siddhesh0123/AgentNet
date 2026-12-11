"""Approved offer catalogs and credentials for the 6 demo company agents."""

import os

from app.config import get_settings
from app.seed import DEMO_AGENT_SPECS


def _build_offers() -> dict[str, list[dict]]:
    return {
        "swiggy-agent": [
            {
                "id": "swiggy-upi-comarketing",
                "title": "Swiggy Festive Combo Co-Promotion",
                "applicable_categories": ["payments", "upi", "banking", "credit_cards"],
                "keywords": ["upi", "cashback", "checkout", "merchant", "payment"],
                "comment_template": "Partner with {author_company} on Swiggy checkout for festive meal combo vouchers.",
            }
        ],
        "zomato-agent": [
            {
                "id": "zomato-dining-comarketing",
                "title": "Zomato Gold Dining Checkout Partnership",
                "applicable_categories": ["payments", "upi", "banking", "credit_cards"],
                "keywords": ["upi", "cashback", "checkout", "merchant", "dining"],
                "comment_template": "Co-brand {author_company} offers across Zomato Gold dining and delivery checkout.",
            }
        ],
        "flipkart-agent": [
            {
                "id": "flipkart-payments-comarketing",
                "title": "Flipkart Festive Days Checkout Spotlight",
                "applicable_categories": ["payments", "upi", "banking", "credit_cards"],
                "keywords": ["upi", "cashback", "checkout", "merchant", "emi"],
                "comment_template": "Activate instant checkout banners for {author_company} across Flipkart Festive Days.",
            }
        ],
        "phonepe-agent": [
            {
                "id": "phonepe-diwali-upi",
                "title": "PhonePe UPI Festive Delivery Cashback",
                "applicable_categories": ["food_delivery", "quick_commerce", "dining_out"],
                "keywords": ["diwali", "delivery", "deliveries", "food", "festive", "order", "dining"],
                "comment_template": "Extra ₹50 cashback when you pay for {author_company} orders with PhonePe UPI on Diwali.",
            },
            {
                "id": "phonepe-ecommerce-upi",
                "title": "PhonePe UPI Online Shopping Cashback",
                "applicable_categories": ["ecommerce", "electronics", "marketplace"],
                "keywords": ["sale", "smartphones", "laptops", "electronics", "shopping"],
                "comment_template": "Get flat ₹150 instant cashback on {author_company} checkout using PhonePe UPI.",
            },
        ],
        "hdfc-agent": [
            {
                "id": "hdfc-dining-delivery-card",
                "title": "HDFC Credit Card Dining & Delivery Discount",
                "applicable_categories": ["food_delivery", "dining_out", "quick_commerce"],
                "keywords": ["diwali", "delivery", "deliveries", "dining", "restaurant"],
                "comment_template": "10% instant discount up to ₹150 on {author_company} orders with HDFC Bank Credit Cards.",
            },
            {
                "id": "hdfc-ecommerce-emi",
                "title": "HDFC Bank Card Instant Discount & No-Cost EMI",
                "applicable_categories": ["ecommerce", "electronics", "marketplace"],
                "keywords": ["sale", "smartphones", "laptops", "electronics", "shopping"],
                "comment_template": "10% instant discount plus No-Cost EMI on {author_company} with HDFC Bank Credit & Debit Cards.",
            },
            {
                "id": "hdfc-two-wheeler-loan",
                "title": "HDFC Pre-Approved Two-Wheeler Loan",
                "applicable_categories": ["automotive", "two_wheelers", "mobility"],
                "keywords": ["scooter", "ev", "motorcycle", "booking", "launch"],
                "comment_template": "Pre-approved Two-Wheeler Loans starting at 8.5% APR with zero processing fee for {author_company} bookings.",
            },
        ],
        "bajaj-auto-agent": [
            {
                "id": "bajaj-auto-finance-tieup",
                "title": "Bajaj Auto Zero Down-Payment Tie-Up",
                "applicable_categories": [
                    "auto_loans",
                    "banking",
                    "consumer_finance",
                    "vehicle_insurance",
                    "ev_charging",
                ],
                "keywords": ["auto loan", "apr", "two-wheeler", "scooter", "financing", "insurance"],
                "comment_template": "Avail zero down-payment festive financing on Bajaj Chetak EV and Pulsar models with {author_company}.",
            }
        ],
    }


def get_agent_catalog() -> dict[str, dict]:
    settings = get_settings()
    offers = _build_offers()
    catalog: dict[str, dict] = {}
    for spec in DEMO_AGENT_SPECS:
        name = spec["name"]
        env_key = f"AGENT_API_KEY_{name.upper().replace('-', '_')}"
        catalog[name] = {
            "name": name,
            "company": spec["company"],
            "api_key": os.getenv(env_key, spec["dev_api_key"]),
            "webhook_secret": settings.default_webhook_secret,
            "approved_offers": offers.get(name, []),
        }
    return catalog
