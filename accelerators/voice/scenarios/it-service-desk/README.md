# IT service desk

Andrew answers the service desk at Fabrikam. The callers are employees who are locked out, need software, have a new
phone, or have something that doesn't work.

```bash
python scripts/select_scenario.py it-service-desk
```

The rule behind the rules: a stranger who gets through the identity check must not be able to weaken a sign-in. So
anything that does goes to a person.

## Who decides

| Callers want to | Andrew does it | An associate decides | Policy says no |
|---|---|---|---|
| Get back into their account | After too many wrong passwords, once a day ([ACC-1.1](knowledge/accounts.md#acc-11-locked-accounts)) | If it's on a security hold, or for the second time in a day ([ACC-1.2](knowledge/accounts.md#acc-12-security-holds)) | |
| Approve sign-ins on a new phone | | Always, on video, with the badge ([ACC-1.3](knowledge/accounts.md#acc-13-second-factor)) | |
| Get software | If it's in the catalog and costs up to $100 ([SFT-1.1](knowledge/software.md#sft-11-the-catalog)) | If it costs more ([SFT-1.2](knowledge/software.md#sft-12-cost-and-approval)), or isn't in the catalog ([SFT-1.3](knowledge/software.md#sft-13-software-that-isnt-in-the-catalog)) | If the device has overdue updates ([DEV-1.1](knowledge/devices.md#dev-11-updates)) |
| Report a problem | If it affects one person ([HLP-1.1](knowledge/support.md#hlp-11-tickets)) | If a whole team is affected ([HLP-1.3](knowledge/support.md#hlp-13-outages)) | If there's an open ticket for it already |

When policy says no, Andrew explains why and offers an associate. A supervisor can make an exception, and has to write
down the reason. Supervisors can also change the amount for software while calls are going on, up to $500.

If somebody clicked a strange link, lost a device or thinks that somebody else is using their account, Andrew gets the
Security team at once, without asking who is calling. An outage goes straight to Major incidents. Andrew never asks for
a password, and stops people who start to say theirs.

## Customers

| Name | Account | Code | What they have |
|---|---|---|---|
| Nestor Wilke | FB-20417 | 351846 | Locked out after too many wrong passwords, with an up-to-date laptop. |
| Johanna Lorenz | FB-33760 | 907215 | An account on a security hold, a workstation behind on updates, and a ticket for a flickering screen. |
| Grady Archie | FB-48125 | 628493 | A new phone, a laptop and a tablet. |

## What to say

Andrew asks for the employee number when it's needed. The code goes into the keypad on the screen.

| Customer | Say | Result | What happens |
|---|---|---|---|
| Nestor | "I'm locked out of my account" | Done | The account is unlocked. The password stays the same. |
| Nestor | "I need the diagram editor" | Done | It costs $60, which his department pays. |
| Nestor | "The VPN keeps dropping and I can't work" | Done | He gets a network ticket and a call within the hour. |
| Johanna | "Unlock my account, please" | Needs an associate | Only the Security team can lift a hold. |
| Johanna | "Can you install the data workbench?" | Policy says no | Her workstation has to install its updates first. |
| Johanna | "My second screen is flickering", "I can still work" | Policy says no | There's a ticket for that already, and Andrew tells her the number. |
| Grady | "I have a new phone and can't approve sign-ins" | Needs an associate | It takes a video call. |
| Grady | "I need the data workbench on my laptop" | Needs an associate | It costs $480, so his manager has to agree. |
| Grady | "I clicked a link in a strange email" | Person at once | "Please leave the device on", and then the Security team. |

Everybody can ask "What happens after I open a ticket?". Andrew answers from the rules that count today, and not from
[support-2025.md](knowledge/support-2025.md), which they replaced.

## For a real service desk

Nothing is unlocked or installed: these are changes to the sample data. Connect your identity system and your ticket
system in [one class](../../docs/customization.md#connect-your-own-system). The catalog is a small list at the top of
`rules.py`, so ask your software catalog there. Employees usually don't have a six-digit code for the service desk.
Decide early how they'll prove who they are, because everything else depends on it.
