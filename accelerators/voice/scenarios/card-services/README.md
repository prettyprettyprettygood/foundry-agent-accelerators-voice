# Card services

Brian answers for Woodgrove Bank. People call because they lost a card, don't agree with a charge, or want a late fee
taken off.

```bash
python scripts/select_scenario.py card-services
```

Brian never judges whether something is fraud, and never says who is right in a dispute. But Brian locks a card within
seconds, because that helps right away and can be undone.

## Who decides

| Callers want to | Brian does it | An associate decides | Policy says no |
|---|---|---|---|
| Lock a card | Always ([CRD-1.1](knowledge/cards.md#crd-11-locking-a-card)) | | |
| Replace a lost, stolen or damaged card | If the address didn't change in the last 30 days ([CRD-1.2](knowledge/cards.md#crd-12-lost-stolen-and-damaged-cards)) | If it did, because somebody else could be waiting for the card ([CRD-1.4](knowledge/cards.md#crd-14-after-a-change-of-address)) | If a new card is on its way already |
| Dispute a charge | Within 60 days, up to $200, with a temporary credit ([DSP-1.1](knowledge/disputes.md#dsp-11-how-disputes-work), [DSP-1.3](knowledge/disputes.md#dsp-13-temporary-credit)) | If it's older or larger, or if the caller didn't make the purchase ([DSP-1.4](knowledge/disputes.md#dsp-14-purchases-the-customer-didnt-make)) | While it's pending ([DSP-1.2](knowledge/disputes.md#dsp-12-pending-charges)) |
| Get out of a late fee | Once in 12 months, up to $35 ([FEE-1.1](knowledge/fees.md#fee-11-waiving-a-late-fee)) | Every other time | |

When policy says no, Brian explains why and offers an associate. A supervisor can make an exception, and has to write
down the reason.

Supervisors can change both amounts while calls are going on, up to $500 for a disputed charge and $50 for a fee. On the
phone, an associate decides about every new card. If a lost or stolen card has to wait for one, Brian offers to lock it
first.

If somebody else is using the card, or if the caller has trouble making payments, Brian gets a person at once.

Brian never asks for a card number, an expiration date or a security code, and stops people who start to read one out.

## Customers

| Name | Account | Code | What they have |
|---|---|---|---|
| Adele Vance | WB-61204 | 463829 | A double charge at a coffee shop, a larger charge, and a first late fee. |
| Pradeep Gupta | WB-72995 | 185560 | A new address, and an expensive charge from a travel agency. |
| Henrietta Mueller | WB-84310 | 739014 | A pending charge, and a second late fee within a year. |

## What to say

Brian asks for the account number when it's needed. The code goes into the keypad on the screen.

| Customer | Say | Result | What happens |
|---|---|---|---|
| Adele | "Fourth Coffee charged me twice" | Done | The charge of $46.20 is disputed, and she gets a temporary credit tomorrow. |
| Adele | "Can you take off the late fee?" | Done | It's the first one in 12 months. |
| Adele | "I can't find my card, please lock it" | Done | New purchases are declined until she unlocks it in the app. |
| Pradeep | "I lost my card" | Needs an associate | His address changed nine days ago. Brian locks the card first, so nobody can use it while he waits. |
| Pradeep | "The charge from Margie's Travel has the wrong amount" | Needs an associate | It's more than the $200 that Brian may credit. |
| Pradeep | "Someone else is using my card" | Person at once | The Fraud team, before Brian asks who is calling. |
| Henrietta | "I never got my order from Alpine Ski House" | Policy says no | The charge is pending and can still change. |
| Henrietta | "Please waive my late fee" | Needs an associate | One was waived 120 days ago. |
| Henrietta | "I'm having trouble making payments" | Person at once | Brian doesn't give financial advice. |

You don't have to be a customer to ask "How do disputes work?". Brian answers from the policy in force.
[fees-pilot.md](knowledge/fees-pilot.md) is a draft that would waive every late fee, so Brian doesn't know about it.

## For a real bank

No card is locked, and no money moves: these are changes to the sample data. Connect your card system in [one
class](../../docs/customization.md#connect-your-own-system). A six-digit code and an account number may not be enough to
prove who is calling a bank, so check that with your security and compliance teams first. The same goes for the words.
How a bank confirms a dispute, and within how many days it answers, is regulated in many places.
