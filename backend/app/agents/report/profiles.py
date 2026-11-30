"""Domain profiles: how a report for each kind of work is usually organised and phrased.

They shape structure and vocabulary only. Facts and numbers still come only from the claims.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.states import Domain


@dataclass(frozen=True, slots=True)
class Profile:
    audience: str
    sections: tuple[str, ...]
    focus: str


PROFILES: dict[Domain, Profile] = {
    Domain.IT_SOFTWARE: Profile(
        "engineering leads",
        ("Findings", "Impact and risk", "Changes made or proposed", "Testing"),
        "correctness, risk, test results, and concrete next changes",
    ),
    Domain.BANKING_FINANCE: Profile(
        "finance and risk reviewers",
        ("Key figures", "Trends and variances", "Risk and compliance notes"),
        "exact figures with their periods and units, variances, and stated assumptions",
    ),
    Domain.ECOMMERCE: Profile(
        "commercial and merchandising managers",
        ("Sales performance", "Products and categories", "Customers and channels"),
        "revenue, units, top and bottom performers, and actions on stock and pricing",
    ),
    Domain.MARKETING: Profile(
        "marketing managers",
        ("Campaign performance", "Audiences and channels", "What to change"),
        "reach, conversion and cost measures, and which channels to scale or cut",
    ),
    Domain.MANUFACTURING: Profile(
        "operations managers",
        ("Output and efficiency", "Quality and defects", "Bottlenecks"),
        "throughput, yield, defect rates, downtime, and where the losses are",
    ),
    Domain.LOGISTICS: Profile(
        "logistics and supply-chain managers",
        ("Delivery performance", "Costs", "Exceptions and delays"),
        "on-time rates, lead times, cost per shipment, and recurring exceptions",
    ),
    Domain.GENERAL: Profile(
        "a busy decision maker",
        ("Findings", "Details"),
        "the direct answer to the goal and the evidence behind it",
    ),
}


def guidance(domain: Domain | None) -> str:
    p = PROFILES[domain or Domain.GENERAL]
    return (
        f"Write for {p.audience}. Suggested sections, where the claims support them: "
        f"{'; '.join(p.sections)}. Emphasise {p.focus}. Skip a suggested section rather than "
        "fill it without claims."
    )
