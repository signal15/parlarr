# Translation and costs

<!-- The text below is the "translation" section of README.md (pymdownx.snippets). -->

--8<-- "README.md:translation"

## Choosing a model

Each model field in Settings → Translation (**Translation model**, and **Hybrid fusion model** and
**Review model** when you customise them) and the model field of the setup wizard list the models
the chosen provider offers. Type to search the list, or type any model ID: servers without a model
list, and models the list leaves out, still work. The list comes from Parlarr's server, so your API
key never reaches the browser; it is kept for five minutes, and the refresh button next to the
field asks the provider again. Anthropic models that are deprecated show their retirement date;
retired models are not listed.

A model without an entry in the price table (Settings → Translation → Costs) gets a short hint
under the field: while **Pause on unknown price** is on (Budgets), jobs that use such a model pause
before translating. Add a price for it, or resume those jobs and override the budget. A model on an
OpenAI-compatible server on your own network gets no hint, but its jobs pause the same way: give it
a price table entry of 0 to let them run.

## Retired models

Providers retire models. Once a day, and right after you save Settings → Translation, the task
**Check the translation models** (System → Tasks) asks each provider in use whether it still
offers the configured models:

- A model it no longer offers becomes a warning on System → Status, for example "Translation model
  claude-example-1 is no longer offered by Anthropic; choose another in Settings → Translation (the
  newest model of its line is claude-example-2)". Anthropic sends each model's line (Haiku, Sonnet,
  Opus, ...), so the warning names the newest model of the same line; an OpenAI-compatible server
  sends no such data, so no replacement is named. Parlarr never switches models on its own: cost
  and quality would change without anyone noticing.
- An Anthropic model that is deprecated becomes a warning too, with its retirement date, so you
  can switch before it stops working.
- Each new warning is sent once to the notification targets in Settings → Connect whose
  **Model retired** event is on (it is on by default).
- A model list that cannot be fetched (no API key, the server is down, an error answer) never
  counts as a retired model.

While a model is missing, jobs that would use it pause before they spend anything, with the reason
"model no longer offered" in Activity → Queue; the job details name the model. A job that finds its
model gone in the middle of a run pauses the same way and keeps the batches it has finished. Choose
another model in Settings → Translation and save: the check runs again, and the paused jobs resume
with the new model (and the current provider settings and price table) from where they stopped.
**Resume** on a single job does the same.
