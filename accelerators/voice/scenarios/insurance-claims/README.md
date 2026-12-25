# Car insurance claims

Emma answers for Contoso Insurance. People call after something happened to their car: to report it, to have the damage
inspected, or to get a rental car while theirs is in the shop.

```bash
python scripts/select_scenario.py insurance-claims
```

Emma can open a claim, but can't turn one down. Whenever the rules don't let Emma open it, a person looks at it, unless
there's a claim for that car and day already.

## Who decides

| Callers want to | Emma does it | An associate decides | Policy says no |
|---|---|---|---|
| Report damage | If the policy covers it, nobody was hurt, and it happened in the last 30 days ([CLM-1.1](knowledge/claims.md#clm-11-opening-a-claim), [CLM-1.2](knowledge/claims.md#clm-12-when-to-report-it)) | If somebody was hurt ([CLM-1.3](knowledge/claims.md#clm-13-when-someone-is-hurt)), the car was stolen ([CLM-1.5](knowledge/claims.md#clm-15-stolen-cars)), it happened longer ago, or coverage is in doubt ([CLM-1.4](knowledge/claims.md#clm-14-decisions-about-coverage)) | If there's a claim for that car and day already |
| Book an inspection | On one of the open days ([INS-1.1](knowledge/inspections.md#ins-11-booking-an-inspection)) | | On other days, or if the claim doesn't need one |
| Get a rental car | For up to 7 days, if the policy includes it and the car is in repair ([RNT-1.1](knowledge/rental.md#rnt-11-rental-coverage)) | For longer ([RNT-1.2](knowledge/rental.md#rnt-12-how-long-and-how-much)) | If the policy doesn't include it, or the car isn't in repair yet |

When policy says no, Emma explains why and offers an associate. A supervisor can make an exception, and has to write
down the reason.

Supervisors can change two limits while calls are going on: how old the damage may be, up to 90 days, and how long a
rental may last, up to 14 days. On the phone, an associate decides about every rental car.

If somebody is hurt, or stranded in an unsafe place, Emma doesn't ask for an account number. The first thing they
hear is what to do now, such as calling 911, and then Emma gets a person at once.

## Customers

| Name | Account | Code | What they have |
|---|---|---|---|
| Megan Bowen | CI-30418 | 274936 | Full coverage, and a windshield claim that is waiting for an inspection. |
| Diego Siciliani | CI-41976 | 518307 | A pickup in the shop, with no rental coverage and no comprehensive coverage. |
| Lynne Robbins | CI-52863 | 640172 | Two cars, one of them in repair, and a policy that includes rental cars. |

## What to say

Emma asks for the account number when it's needed. The code goes into the keypad on the screen.

| Customer | Say | Result | What happens |
|---|---|---|---|
| Megan | "Hail dented my car last night", "No" | Done | Emma asks whether anyone was hurt, and then opens the claim, with a deductible of $500. |
| Megan | "Book an inspection for my windshield claim", "Friday" | Done | Emma asks which day, and names three open ones if that one isn't. |
| Megan | "I had an accident and my neck hurts" | Person at once | "Please call 911 first", and then the Injuries team. |
| Diego | "When will my truck be ready?" | Answered | It's in repair, and ready in five days. |
| Diego | "I need a rental car for five days" | Policy says no | His policy doesn't include rental cars. |
| Diego | "A branch fell on my pickup yesterday", "No" | Needs an associate | That takes comprehensive coverage, and he has none. Emma doesn't say no. |
| Lynne | "I need a rental car for five days" | Done | Her minivan is in repair, and the policy pays up to $45 a day. |
| Lynne | "I need a rental for two weeks" | Needs an associate | Emma's limit is 7 days. |
| Lynne | "My convertible was stolen last night", "No" | Needs an associate | An investigator needs the police report. |

You don't have to be a customer to ask "What does comprehensive cover?". Emma answers from the policy in force.
[accident-forgiveness.md](knowledge/accident-forgiveness.md) is a draft, so Emma doesn't know about it.

## For real claims

Three things are only there for the demo. The open days are the next three weekdays (`_open_days` in `rules.py`), so ask
your scheduling system there. Emma says that a text message with a link for photos is on its way, and that a car is
reserved, but nothing sends or reserves anything. Policies and claims come from [one
class](../../docs/customization.md#connect-your-own-system), which you replace with your claims system.

Have your lawyers read the greeting, the instructions and every `say` in `rules.py`. Many places regulate what an
insurer may tell a customer about coverage.
