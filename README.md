# Private daily Telegram digest (v2)

Generic public source; no Telegram messages, user identifiers, report artifacts or credentials are stored in this repository. Telegram and model credentials live only in encrypted GitHub Actions secrets. The state branch contains AES-256-GCM encrypted delivery receipts and counts, never transcripts or reports. Logs contain phase names and fixed reasons only (a fixed list of this code's own error messages and model finish reasons), never message text or model output.

## What it does

Every morning it reads the previous local day (UTC+5) from the owner's Telegram account and sends the owner, through the delivery bot, a short message and a detailed HTML file:

- **Channels** (public posts): the most interesting items, with "халява" (free access, trials, promo codes, credits) first. Reposts of the same news are folded together.
- **Link check** for every shown item: does the site open, is it the brand's official domain, is it a lookalike or punycode domain, does the page ask for a wallet, seed phrase or card, does it say the offer has ended. This is evidence, not a guarantee.
- **Key points** at the top, assembled by code from the verified parts: important dialogs, meetings, questions waiting for an answer, the best channel items.
- **People**: every private dialog of the day is reviewed whole by the local model, with up to 20 earlier messages as context: what it was about, the atmosphere of the conversation (described from the words used, never as a diagnosis), meetings and agreements with their status, what the other person said they like or what is happening in their life, open questions and the owner's own promises. Every point carries real quotes.
- **Groups**: who is waiting for a reply (built by code, no model), and a local-model review of messages that mention or answer the owner.

## Privacy split

- Channel posts are public, so only they go to an external model: OpenRouter's free models (`openrouter/free` by default, or the repository variable `OPENROUTER_MODEL` with a `:free` id). Zero price is enforced and checked in every response; a paid route fails the run.
- Private dialogs and groups never leave the runner. Only trusted code and the pinned Qwen3-4B model (llama.cpp, checksum-verified, loopback only, no secrets in its environment) read them. The model reads them in small parts with short answers so each request fits a CPU runner; private people first, then groups, then bots. A request is capped at 7 minutes; a dialog that does not fit is retried once with its latest half, and anything that cannot finish is skipped and counted, never guessed. Dialogs waiting for a reply go first. These notes about people exist only in the report sent to the owner: they are never stored, committed or logged. In groups, only the owner's own messages, mentions of him and replies to him, with two messages of context, are given to the model; other group chatter is only counted.
- Phases run as separate workflow steps with only the secrets each needs: collect (Telegram), channels (OpenRouter key, reads only the channel file), links (no secrets), chats (no secrets), deliver (bot token, state key). They share only the runner's temporary folder, which is deleted with the runner.
- Telegram content is untrusted data. Model output is accepted only as schema-valid JSON; every item must cite real collected posts; links shown are the ones collected from the posts by code, never written by a model.

## Schedule and delivery

Daily trigger 03:37 UTC prepares yesterday and waits until 10:00 local to deliver; recovery trigger 07:17 UTC retries an undelivered day. If the channel model fails, nothing is sent and the recovery run retries. If the link check or the local chat review fails or runs out of time (`OFFLINE_BUDGET_MINUTES`, default 85), the digest is still delivered and says so. Delivery saves `sending` before and `sent` after each part and never blindly repeats an uncertain send.

Use a dedicated Telegram session for the cloud runner, never concurrently from a local client. A bot token cannot read the owner's history. An expired session needs a new interactive login.

Required secrets: TELEGRAM_API_ID, TELEGRAM_API_HASH, TELEGRAM_SESSION, TELEGRAM_OWNER_ID, TELEGRAM_BOT_TOKEN, OPENROUTER_API_KEY, STATE_ENCRYPTION_KEY (base64 32 random bytes). Optional repository variables: OPENROUTER_MODEL, OFFLINE_BUDGET_MINUTES.

Tests: `python -m unittest test_cloud test_offline test_digest -q`. See AGENT_ENVIRONMENT.md for the operating contract.
