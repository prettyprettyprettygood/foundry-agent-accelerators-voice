"""Made-up policyholders of Contoso Insurance. Docs and test calls name their numbers and codes, so keep those.

`day(-3)` is three days before today, so a demo always has something that arrives tomorrow.
"""

from __future__ import annotations

from core.models import Days, Sample

from .models import Claim, Policyholder, Vehicle


def build(day: Days) -> list[Sample]:
    return [
        Sample(code="274936", customer=Policyholder(
            id="CI-30418", name="Megan Bowen", phone="+1 555 0126", center="Redmond",
        ), records=[
            Vehicle(id="VH-5512", date=day(-410), name="silver hatchback", status="insured",
                    coverage=["liability", "collision", "comprehensive"], deductible=500, rental_coverage="yes"),
            Claim(id="CL-70231", date=day(-3), vehicle_id="VH-5512", vehicle="silver hatchback", incident="glass",
                  happened_on=day(-4), injuries="no", deductible=500, status="waiting for inspection"),
        ]),
        Sample(code="518307", customer=Policyholder(
            id="CI-41976", name="Diego Siciliani", phone="+1 555 0163", center="Tacoma",
            desk_note="Asked about adding comprehensive coverage last month. The quote is still open.",
        ), records=[
            Vehicle(id="VH-6034", date=day(-890), name="blue pickup", status="insured",
                    coverage=["liability", "collision"], deductible=1000, rental_coverage="no"),
            Claim(id="CL-69544", date=day(-12), vehicle_id="VH-6034", vehicle="blue pickup", incident="collision",
                  happened_on=day(-13), injuries="no", deductible=1000, status="in repair", ready=day.working(5)),
        ]),
        Sample(code="640172", customer=Policyholder(
            id="CI-52863", name="Lynne Robbins", phone="+1 555 0191", center="Bellevue",
        ), records=[
            Vehicle(id="VH-7120", date=day(-1200), name="white minivan", status="insured",
                    coverage=["liability", "collision", "comprehensive"], deductible=250, rental_coverage="yes"),
            Vehicle(id="VH-7121", date=day(-200), name="red convertible", status="insured",
                    coverage=["liability", "collision", "comprehensive"], deductible=500, rental_coverage="yes"),
            Claim(id="CL-70102", date=day(-8), vehicle_id="VH-7120", vehicle="white minivan", incident="collision",
                  happened_on=day(-9), injuries="no", deductible=250, status="in repair", ready=day.working(4),
                  desk_note="The shop is waiting for a part. The date may slip."),
        ]),
    ]
