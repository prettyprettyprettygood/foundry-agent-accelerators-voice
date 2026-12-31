# One call, step by step

Casey Jensen ordered a helmet today and calls to cancel it. This page follows the call through the code, from the first
ring to the audit trail. The last table links every rule to the code that enforces it and to the tests that hold it
there.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="diagrams/call-dark.svg">
  <img alt="A call in seven steps: call, talk, verify, propose, check, agree, record. From the check, an associate can take over or call back. A supervisor can watch, limit and stop the assistant. When the assistant is lost, the call waits for an associate. When nobody is free, the request becomes a callback. When the caller hangs up without a yes, nothing has changed." src="diagrams/call-light.svg" width="100%">
</picture>

You can make this call yourself. [Run the app](../README.md#run-it-locally), pick Casey Jensen and choose "Cancel my
helmet order". Choose **Behind the call** to see the tool calls and decisions as they happen.

## The call

1. **The call is registered.** [`Switchboard.answer`](../src/api/core/switchboard.py) checks that a line is free, and
   [`Calls.open`](../src/api/core/calls.py) writes the call down. It gets an ID for people and a reference for the
   agent. The reference is long and random, and only its hash is stored. Every tool needs it, and it leads to this one
   call, so the model can't act for anybody else.
2. **Ava answers.** [`Foundry.connect`](../src/api/core/links/foundry.py) starts a session with the voice agent and
   passes it the reference. From now on, [`Conversation`](../src/api/core/conversation.py) sends Casey's voice to the
   agent and plays what comes back. The page reports how much it has played, so the API knows what Casey has heard.
3. **Casey asks: "Cancel my helmet order."** The agent has to find out who is calling. If it tried to read the orders
   first, [`Identity.verified`](../src/api/core/identity.py) would turn it down and tell it what to ask for.
4. **Casey types the code.** With the account number, the agent calls `verify_caller`, and
   [`Identity.verify`](../src/api/core/identity.py) opens a keypad on the page. The six digits go from there to
   [`Identity.submit`](../src/api/core/identity.py). The agent only gets the result: "Thank you, Casey. You're
   verified."
5. **The agent proposes.** It reads Casey's orders with `lookup_records`, then calls `propose_action` for `cancel_order`
   and `SO-48215`. A request from Foundry has to pass [`AgentGate.check`](../src/api/core/auth.py), which knows the
   identity of your project, and [`Toolbox.call`](../src/api/core/tools.py), which checks the arguments.
6. **The API decides.** [`Actions.decide`](../src/api/core/actions.py) asks the scenario's rules. The order isn't
   packed, and $89 is below the limit, so it ends here:

   <!-- from scenarios/retail-orders/rules.py -->
   ```python
   if order["total"] > limit:
       return human(f"The order total is above {money(limit)}.", "ORD-2.1", queue="orders", total=order["total"],
                    say="For an order of that size, an associate needs to confirm the cancellation.")
   return allow("The order hasn't been packed.", "ORD-2.1", total=order["total"])
   ```

   The supervisors' switches come next, and they can only make the answer stricter. It stays `allow`, so the API words
   the sentence that Casey has to agree to: "I'll cancel order S O, 4 8 2 1 5, the Trail 3 helmet, and refund $89 to
   your Visa ending in 4242. Should I go ahead?" So far, nothing has changed.
7. **Casey says "Yes, please."** The agent calls `confirm_action`, but that's only what the agent says.
   [`Actions.confirm`](../src/api/core/actions.py) asks [`Witness.agreement`](../src/api/core/consent.py), which knows
   what was said in the call. Ava said the sentence word for word, Casey heard it to the end, nothing else was said
   after it, and the answer is a clear yes with nothing else in it.
8. **The order changes.** [`Actions.execute`](../src/api/core/actions.py) lets
   [`Records.apply`](../src/api/core/records.py) read Casey's records again, and the rules decide again. Then the
   cancellation and a note about it are saved together. If the same request comes a second time, the note is there, and
   nothing happens.
9. **The call ends.** Casey hears the reference number and needs nothing else. The agent calls `wrap_up` and says
   goodbye. When Casey says goodbye, too, or nothing for a few seconds, the API
   [hangs up](design-decisions.md#when-both-have-said-goodbye).
   [`Engine.end_call`](../src/api/core/engine.py) closes the call. From then on, its reference opens nothing.

To see the second decision in step 8, open the [supervisor page](http://localhost:8000/supervisor) in another window
before you agree, turn off **Ava makes changes**, and then say yes. The order stays as it is, and Ava offers an
associate.

## The change, message by message

```mermaid
sequenceDiagram
    actor Casey
    participant Agent as Voice agent
    participant API
    participant Storage as Table Storage
    Agent->>API: propose_action: cancel_order, SO-48215
    API->>Storage: read Casey's records
    Note over API: Rules, limits and switches: allow
    API->>Storage: save the proposal
    API-->>Agent: the sentence to read back
    Agent->>Casey: "I'll cancel order … Should I go ahead?"
    Casey->>Agent: "Yes, please."
    Agent->>API: confirm_action: P1
    Note over API: Was all of it heard? Is that a clear yes?
    API->>Storage: read the records again
    Note over API: The same rules once more: allow
    API->>Storage: the change and the note, together
    API-->>Agent: done, and the reference number
    Agent->>Casey: "That's cancelled. …"
```

The picture leaves out that the sound of the call goes through the API. That's how it knows what was said. If somebody
else changes Casey's records between the last two storage steps, the save fails, and
[`Records.apply`](../src/api/core/records.py) starts again with what is true now.

## What is left of the call

These are the entries in the audit trail. On the supervisor page they are in the details of the call, under **What
happened**:

| Entry | By | What it says |
|---|---|---|
| `call_started` | system | A call in the browser |
| `code_requested` | ai | |
| `verified` | caller | `AW-10427`, with the keypad on the screen |
| `records_read` | ai | The numbers of the orders that the agent has seen |
| `action_proposed` | ai | Cancel `SO-48215`, allowed by `ORD-2.1`: "The order hasn't been packed." |
| `action_completed` | ai | The reference number, the sentence that Ava read out, and Casey's answer |
| `wrapped_up` | ai | The request was resolved |
| `call_ended` | system | The assistant finished the call |

## When a call goes differently

| What happens | Where the code turns off | What follows |
|---|---|---|
| Policy leaves the decision to people | [`Actions.decide`](../src/api/core/actions.py) says `human` | The request waits for an approval. The agent offers a person, and [`Handoffs.request`](../src/api/core/handoff.py) puts the call in the queue. |
| Something can't wait for that person, such as locking a lost card | The rule names it as [`meanwhile`](customization.md#change-a-rule-or-a-limit) | The agent offers to do that first, asks for a yes to it, and offers the person afterwards. |
| Policy says no | [`Actions.decide`](../src/api/core/actions.py) says `refuse` | The agent explains why and offers a person. Only a supervisor can make an exception, with a reason. |
| The agent gets a person before the caller has heard why | [`Actions.explain_first`](../src/api/core/actions.py), or [`Engine.request_handoff`](../src/api/core/engine.py) if no policy answers their question | The agent is sent back once, to explain it and to ask whether they'd like one. |
| Something urgent comes up while the caller waits | [`Handoffs.request`](../src/api/core/handoff.py) | The request moves to the front, and to the queue for the new reason. |
| An associate takes the call | [`Desk.claim`](../src/api/core/desk.py) | The agent's session closes, and [`CallRelay.join`](../src/api/core/relay.py) connects the two people. |
| The associate approves the request | [`Desk.approve`](../src/api/core/desk.py) | [`Actions.execute`](../src/api/core/actions.py) makes the change, exactly as in step 8, but in the associate's name. |
| The agent gets a word of the sentence wrong, or adds one | [`heard_as`](../src/api/core/readback.py) | Nothing changes, whatever the caller says, and the agent has to say the sentence again. |
| The caller hesitates: "I guess so" | [`classify`](../src/api/core/replies.py) | Nothing changes, and the agent asks "Just to be sure, should I go ahead?" |
| The caller agrees and adds something: "Okay, but keep the socks" | [`classify`](../src/api/core/replies.py) | Nothing changes. The agent deals with that first, and then says the whole sentence again. |
| The caller asks for two things at once, and the agent proposes both | [`Actions.prepare`](../src/api/core/actions.py) | The second is turned away until the caller has answered the first. A yes that they've just given stays good. Anything else they say makes room for the second, such as "No, wait, to my home". |
| The agent said something else before the yes | [`judge`](../src/api/core/consent.py) | Nothing changes, and the agent has to say the whole sentence again. Nobody can tell what the yes was about. |
| The record changes before the yes | [`Actions.execute`](../src/api/core/actions.py) | The rules decide again, and the sentence is written again. If either comes out different, nothing changes. The agent explains why, or reads out the new sentence. |
| The caller hangs up | [`Engine.end_call`](../src/api/core/engine.py) | Without a yes, nothing has changed. If they were waiting for a person, [`Handoffs.caller_left`](../src/api/core/handoff.py) turns the request into a callback, or closes it if there's no number to call. |
| The caller's connection breaks | [`CallRelay.again`](../src/api/core/relay.py) | The call waits 30 seconds for the page to connect again, and then goes on where it was. |
| The voice agent stops working | [`CallRelay`](../src/api/core/relay.py) | The caller stays on the line and goes to the queue. |
| The call comes by phone | [`PhoneLine`](../src/api/core/phone_line.py) | Twilio sends the sound to the API, so the call goes the same way. Casey types the code on the phone's keypad. Changes that the scenario marks as risky wait for an associate. |
| Foundry answers the phone by itself | [`Engine.begin_call`](../src/api/core/engine.py) | The API only sees the tool calls. So it has to believe the agent about the yes, and nobody can read along or join. |

## Where each rule is implemented and tested

| Rule | Code | Tests |
|---|---|---|
| Before verification, nobody learns anything about an account. | [`Identity.verified`](../src/api/core/identity.py) | [`test_nothing_about_an_account_before_verification`](../tests/test_identity.py), [`test_wrong_code_and_unknown_account_look_the_same`](../tests/test_identity.py) |
| Earlier calls of a customer stay unknown until the caller is verified. The assistant never gets what associates wrote about them. | [`Memory.tell`](../src/api/core/memory.py) | [`test_nobody_hears_about_them_without_the_code`](../tests/test_memory.py), [`test_what_associates_write_down_stays_with_associates`](../tests/test_memory.py), [`test_a_call_is_never_listed_for_two_customers`](../tests/test_memory.py) |
| A code that is typed on the keypad never reaches the model. | [`Identity.submit`](../src/api/core/identity.py) | [`test_the_code_never_leaves_the_api`](../tests/test_identity.py), [`test_a_wrong_code_can_be_corrected_and_never_shows_up`](../tests/test_live_calls.py) |
| Long numbers that a caller says out loud are hidden before they are saved or shown. | [`Actions.masked`](../src/api/core/actions.py), [`mask_numbers`](../src/api/core/speech.py) | [`test_a_number_that_a_caller_should_not_have_said_is_kept_nowhere`](../tests/test_tools.py), [`test_long_numbers_are_hidden_from_everybody_unless_we_gave_them_out`](../tests/test_live_calls.py) |
| Guessing a code doesn't work, not even with many guesses at once. | [`Identity.submit`](../src/api/core/identity.py) | [`test_three_attempts_per_call`](../tests/test_identity.py), [`test_an_account_locks_across_calls_and_unlocks_later`](../tests/test_identity.py), [`test_parallel_guesses_cannot_outrun_the_limits`](../tests/test_identity.py) |
| A tool call belongs to one call, and a call to one account. | [`Calls.resolve`](../src/api/core/calls.py), [`Records.find`](../src/api/core/records.py) | [`test_a_reference_is_the_only_key_to_a_call`](../tests/test_identity.py), [`test_one_account_per_call`](../tests/test_identity.py), [`test_records_of_another_account_do_not_exist`](../tests/test_identity.py) |
| Only your Foundry project can use the tools. | [`AgentGate.check`](../src/api/core/auth.py) | [`test_only_the_foundry_project_can_call_the_tools`](../tests/test_voice_agent.py), [`test_other_tokens_are_not`](../tests/test_access.py) |
| The rules decide, and once more right before the change. | [`Actions.decide`](../src/api/core/actions.py), [`Actions.execute`](../src/api/core/actions.py) | [`test_the_decision_is_made_again_when_the_record_changes`](../tests/test_actions.py), [`test_a_supervisor_pause_takes_effect_before_the_change`](../tests/test_actions.py) |
| Without a policy section that is in force, there's no change. | [`Actions.decide`](../src/api/core/actions.py) | [`test_no_policy_in_force_means_no_action`](../tests/test_actions.py) |
| Supervisors can hold the assistant back, but never let it do more than the scenario allows. | [`Settings.change`](../src/api/core/settings.py) | [`test_settings_make_the_assistant_more_cautious`](../tests/test_actions.py), [`test_a_supervisor_cannot_allow_what_the_pack_keeps_for_people`](../tests/test_actions.py) |
| When the API hears the call and the caller speaks English, a change needs a clear yes to the whole sentence. | [`Actions.confirm`](../src/api/core/actions.py), [`Witness.agreement`](../src/api/core/consent.py) | [`test_the_model_cannot_confirm_on_the_callers_behalf`](../tests/test_actions.py), [`test_a_change_to_it_is_not_the_read_back`](../tests/test_readback.py), [`test_okay_halfway_through_does_not_agree_to_the_rest`](../tests/test_consent.py), [`test_an_interrupted_read_back_was_not_heard`](../tests/test_consent.py), [`test_a_yes_answers_the_last_question`](../tests/test_consent.py), [`test_there_is_more_in_it_than_a_yes`](../tests/test_replies.py), [`test_a_no_while_we_wait_for_the_transcript_stops_the_change`](../tests/test_actions.py) |
| One yes covers one request. | [`Actions.prepare`](../src/api/core/actions.py) | [`test_of_two_requests_at_once_the_second_waits_for_the_answer_to_the_first`](../tests/test_actions.py), [`test_a_yes_stays_good_while_the_assistant_already_asks_for_the_next_thing`](../tests/test_actions.py) |
| The caller hears every detail that matters, and only that is done. | [`Actions.execute`](../src/api/core/actions.py) | [`test_the_caller_hears_every_detail_that_matters`](../tests/test_packs.py), [`test_only_what_was_read_back_is_done`](../tests/test_actions.py), [`test_an_approval_can_wait_until_the_next_day`](../tests/test_desk.py) |
| On the phone, risky changes wait for a person. | [`Actions.decide`](../src/api/core/actions.py) | [`test_risky_actions_need_a_person_on_the_phone`](../tests/test_actions.py) |
| A change happens once. | [`Records.apply`](../src/api/core/records.py) | [`test_parallel_confirmations_change_the_record_once`](../tests/test_actions.py), [`test_a_yes_that_was_overtaken_by_another_gets_the_same_answer`](../tests/test_actions.py), [`test_two_calls_cannot_return_the_same_item`](../tests/test_actions.py), [`test_the_same_key_changes_a_record_once`](../tests/test_records.py) |
| Your own system has to keep the same promises as the sample data. | [`Records`](../src/api/core/records.py) | [`test_records.py`](../tests/test_records.py), [`test_your_own_system_works_for_a_whole_call`](../tests/test_guides.py) |
| Exceptions to policy need a supervisor and a reason. | [`Desk.approve`](../src/api/core/desk.py) | [`test_going_against_policy_takes_a_supervisor_and_a_reason`](../tests/test_desk.py), [`test_an_associate_may_approve_what_policy_leaves_to_people`](../tests/test_desk.py) |
| Phone calls only come from Twilio, with the password in the address. | [`PhoneAddress`](../src/api/core/phone_address.py) | [`test_only_twilio_gets_in`](../tests/test_twilio.py), [`test_the_password_is_shown_once_and_its_change_is_noted`](../tests/test_twilio.py) |
| Every address of the API checks who is asking, or is on a short list of public ones. | [`routes.py`](../src/api/routes.py) | [`test_every_route_is_either_known_to_be_open_or_checked_below`](../tests/test_access.py), [`test_staff_routes_need_a_role`](../tests/test_access.py) |
| No caller gets lost. | [`CallRelay`](../src/api/core/relay.py), [`Handoffs.caller_left`](../src/api/core/handoff.py) | [`test_a_caller_reaches_a_person_when_the_voice_agent_is_down`](../tests/test_live_calls.py), [`test_a_lost_associate_puts_the_caller_back_in_the_queue`](../tests/test_live_calls.py), [`test_nobody_leaves_a_caller_for_another_one`](../tests/test_live_calls.py), [`test_a_sign_in_that_ends_does_not_cut_off_the_caller`](../tests/test_staff_pages.py), [`test_an_associate_who_comes_at_the_last_moment_keeps_the_caller`](../tests/test_live_calls.py), [`test_nobody_free_becomes_a_callback_for_a_known_caller`](../tests/test_live_calls.py), [`test_a_storage_error_while_a_call_ends_is_repaired`](../tests/test_housekeeping.py), [`test_a_caller_who_leaves_gets_a_callback`](../tests/test_desk.py), [`test_something_urgent_moves_a_caller_who_waits_already_to_the_front`](../tests/test_desk.py) |
| Whatever an error interrupts gets finished, and counts once. | [`Actions.settle`](../src/api/core/actions.py), [`Handoffs.mend`](../src/api/core/handoff.py), [`Engine.after_call`](../src/api/core/engine.py) | [`test_whoever_tries_again_finishes_the_step`](../tests/test_outages.py), [`test_housekeeping_finishes_what_nobody_tries_again`](../tests/test_outages.py), [`test_a_person_is_asked_for_until_storage_answers`](../tests/test_live_calls.py) |
| Old calls are deleted, with everything that belongs to them. | [`delete_old`](../src/api/core/housekeeping.py) | [`test_everything_about_an_old_call_is_deleted`](../tests/test_housekeeping.py), [`test_what_is_deleted_is_forgotten`](../tests/test_memory.py), [`test_a_shorter_period_applies_to_what_is_already_there`](../tests/test_housekeeping.py) |

The tests check one rule at a time. The [offline evaluation](evaluation.md#offline) plays whole calls in every scenario,
with an assistant that cuts corners, and nothing may change that wasn't allowed.
