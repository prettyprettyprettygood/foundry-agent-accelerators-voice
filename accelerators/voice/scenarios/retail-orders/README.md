# Retail orders

Ava answers for Adventure Works, which sells bikes and outdoor gear. People call to find out where their order is, to
cancel it, to have it sent somewhere else, or to return something.

This is the scenario that runs after you clone the repository. If you've switched to another one:

```bash
python scripts/select_scenario.py retail-orders
```

## Who decides

| Callers want to | Ava does it | An associate decides | Policy says no |
|---|---|---|---|
| Cancel an order | If it isn't packed yet and costs up to $500 ([ORD-2.1](knowledge/orders.md#ord-21-cancelling-an-order)) | If it costs more, or if it's packed and the warehouse has to stop it ([ORD-2.2](knowledge/orders.md#ord-22-cancelling-a-packed-order)) | If it has shipped. Ava offers a return instead ([ORD-2.3](knowledge/orders.md#ord-23-orders-that-have-shipped)) |
| Send it to another address | If it isn't packed yet and the address is saved on the account ([ORD-3.1](knowledge/orders.md#ord-31-changing-the-delivery-address)) | If the address is new, because that's how parcels get stolen ([ORD-3.2](knowledge/orders.md#ord-32-using-a-new-address)) | If it's packed or on its way |
| Return an unused item | Within 30 days, up to $300 ([RET-1.1](knowledge/returns.md#ret-11-return-window)) | If it costs more ([RET-2.1](knowledge/returns.md#ret-21-refund-approval)) | After 30 days ([RET-1.4](knowledge/returns.md#ret-14-after-the-return-window)), and for final sale items ([RET-1.2](knowledge/returns.md#ret-12-final-sale)) |
| Return a damaged or wrong item | Within 60 days, up to $300, final sale or not ([RET-1.3](knowledge/returns.md#ret-13-damaged-or-wrong-items)) | If it costs more, or as a warranty claim after 60 days ([WAR-1.2](knowledge/warranty.md#war-12-making-a-warranty-claim)) | |

When policy says no, Ava explains why and offers an associate. A supervisor can make an exception, and has to
write down the reason.

Supervisors can change both amounts while calls are going on, up to $1,000 for a cancellation and $500 for a return. On
the phone, an associate decides about every change of address. If a parcel is missing or late, Ava gets somebody from
the Orders team at once.

## Customers

| Name | Account | Code | What they have |
|---|---|---|---|
| Casey Jensen | AW-10427 | 482915 | A helmet that hasn't shipped, a jacket from last week, and boots past the return window. |
| Morgan Lee | AW-20981 | 730264 | A packed bike, panniers on the way, and a wheelset above the assistant's return limit. |
| Priya Nair | AW-31556 | 615839 | A tent that can still go to another address, and gloves bought as final sale. |

## What to say

Ava asks for the account number when she needs it. The code goes into the keypad on the screen.

| Customer | Say | Result | What happens |
|---|---|---|---|
| Casey | "Cancel my helmet order" | Done | Ava reads back the order and the refund of $89. After a yes, it's cancelled. |
| Casey | "I'd like to return the rain jacket", "It doesn't fit" | Done | She asks for the reason first. The label comes by email. |
| Casey | "Can I still return my hiking boots?", "They don't fit" | Policy says no | The boots arrived 47 days ago. |
| Casey | "Can I still return my hiking boots?", "They're damaged" | Done | Now 60 days count, and not 30. |
| Morgan | "Cancel the mountain bike" | Needs an associate | It's already packed. |
| Morgan | "Where are my panniers?" | Answered | They're on the way and arrive tomorrow. |
| Morgan | "I want to send back the touring wheelset", "I changed my mind" | Needs an associate | $640 is above Ava's limit. |
| Priya | "Send my tent to the cabin" | Done | "Cabin" is one of her three saved addresses. |
| Priya | "I want to return the winter gloves", "They don't fit" | Policy says no | They were final sale. |

You don't have to be a customer to ask "What's your return policy?". Ava answers with the 30 days that count today. The
14 days in [returns-2025.md](knowledge/returns-2025.md) were replaced, so she never mentions them.

## For real orders

Refunds and labels exist only in the sample data. A real call center needs an order system that can say whether an order
is packed, and can cancel it. The place to connect it is
[one class](../../docs/customization.md#connect-your-own-system). Change the 30 and 60 days in `rules.py` and in
`knowledge/returns.md` together, and the amounts in `pack.json`.
