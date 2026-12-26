"""Look-ahead: play a few turns of the likely choices in a simulated battle before choosing (docs/think-ahead-plan.md).

    settings.py    the "look_ahead" block of a model settings file: defaults, limits, what each seat uses
    select.py      from the table of win chances to the policy, the move and the training target
    driver.py      the look-aheads under way of an actor or the bot: which decisions, the frames, the outcome
    advice.py      look-ahead in training: a share of the learner's decisions gets a target for the loss

Off unless a depth is above 0. The rest of the program loads nothing from here before that, except settings.py to check
a block that is there; so this file imports nothing.
"""
