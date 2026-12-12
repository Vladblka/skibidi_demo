from ninja import Schema


class CompanyOut(Schema):
    id: int
    name: str
    industry: str
    region: str
    city: str
    revenue: float | None


class ContextOut(Schema):
    context: dict
