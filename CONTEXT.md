# GameList

A backend service for tracking, rating, and reviewing video games. Users maintain personal game lists, follow games for release notifications, and interact socially through friendships.

## Language

**Lookup Model**:
A named reference/lookup entity whose primary value is its human-readable name, populated from IGDB or manually. Includes `Genre`, `Platform`, `GameMedia`, `GameMode`, `PlayerPerspective`, `ExternalGameSource`, `Company`, `GameEngine`, `GameType`, and `GameStatus`.
_Avoid_: dictionary model, lookup table, reference data, master data

## Relationships

- A **Lookup Model** has a canonical English name; Polish translations are optional and fall back to English when absent.
- A **Game** has a language-neutral `slug` always derived from its English `title`.
- A **Game** has many **Translation Suggestions**, targeting its `title_pl` or `summary_pl` fields.
- A **Report** targets exactly one of: a User's avatar, a User's username, a `GameReview`, a `TranslationSuggestion`, a `GameList`'s note, or a `Collection` (name and/or description) or `CollectionItem`'s note.
- A **User** can file many **Reports** (as `reported_by`) and have many filed against them (as `reported_user`), but never against their own content.
- Accepting a **Report** issues exactly one **Warning** to its target, except when that Report is being closed only because its target was already moderated moments earlier by another Report or a **Direct moderation** action in the same sweep — a target is warned once per moderation event, not once per Report naming it. A **User** with 3 **Warnings** is automatically **Banned**.
- A **User**'s `slug` is derived from `username` and is regenerated (with collision-suffixing) whenever the username changes — unlike `Game.slug`/`Company.slug`, which are frozen at creation and never revisited. See [ADR-0003](docs/adr/0003-regenerate-user-and-collection-slugs-on-username-change.md).
- A **Collection**'s `slug` is derived from its owning **User**'s `username` and the Collection's `name`; it is regenerated whenever the owning User's username changes, keeping it in sync.

## Glossary

**IGDB Import**:
The process by which games are created or updated in the system by fetching data from the IGDB database. The canonical source of truth for game records. Triggers re-normalization of `search_title`. Each run fetches what changed in IGDB since the start of the last complete import of the same kind of data (its **checkpoint**); an interrupted import does not move the checkpoint, nor do the imports that follow it in the same run, because their links to the missing data would be lost. Without a checkpoint everything is fetched.
_Avoid_: sync, game sync, IGDB sync

**Game Video**:
A YouTube-hosted video (trailer, gameplay, etc.) attached to one `Game`, made of a display `name` and the YouTube `video_id` (e.g. `dQw4w9WgXcQ`). Comes only from **IGDB Import**, which mirrors IGDB's list for the game: videos IGDB no longer lists are dropped. Exposed read-only on the game detail, never on list or search results. The `video_id` is YouTube's id, not an IGDB id; the system does not keep IGDB's own record id for a video, and building a watch URL is left to the client.
_Avoid_: trailer (only one kind of video), clip, media (collides with `GameMedia`)

**Title Import**:
The process by which a user matches, by hand, the store games that could not be recognised by their store id: the user picks the correct catalogue game per store entry (or marks it as not a game) and sends all picks to the store link endpoint. The store import suggests the games that have exactly the same title; other candidates come from the regular `title` filter on games. Does not create or modify game records itself.
_Avoid_: list import, text import, paste import, manual import

**Store Mapping**:
A link from one game on one store (`platform` plus `store_id`, e.g. Steam `appid` 220) to one `Game` in our system, created when a user manually matches an unmatched **Library Entry** during **Title Import**, or by an admin directly. Distinct from IGDB's `ExternalGame`, which is read-only IGDB data; a **Store Mapping** is ours and never overwrites it. Resolution order for a store id is an accepted **Store Mapping** first, then the submitter's own pending one, then IGDB `ExternalGame` last, so a mapping always overrides IGDB's data (see [ADR-0023](docs/adr/0023-store-mappings-take-precedence-over-igdb.md)). The first source that knows the id decides; an id that source links to more than one game counts as unmatched, and IGDB likewise decides only when it links the id to exactly one game. Ambiguous or wrong IGDB ids get no special handling or guessing (no preferring one game type over another): they are fixed through the ordinary mapping flow, where the user picks a game and an admin accepts it, or an admin creates the mapping directly through the API.

Lifecycle: `pending` → `accepted` | `rejected`. A pending mapping applies only to its submitter's future syncs; only an admin (`is_staff`) can accept it, which makes it global. At most one accepted mapping exists per `platform`+`store_id`: accepting or admin-creating one supersedes the previous accepted one (marked `rejected`, reason notes the supersession) and auto-rejects other pending ones. A user has at most one pending mapping per `platform`+`store_id`; picking again replaces it. Admin-created mappings are accepted immediately. A mapping may instead mark the store item as **not a game** (a soundtrack, a DLC pack, …): it then has no `Game`, and once accepted (or, for its submitter, while pending) the item is skipped by the store import. It wins over IGDB. Each mapping snapshots the platform's `store_title` so the admin can judge it. Accepting or rejecting never adds or removes entries from any existing `GameList`. Rows are kept permanently.
_Avoid_: external game (that is IGDB's), shop id, alias

**Compare**:
A side-by-side comparison of two users' `GameList` entries, partitioned into three groups: games both users have (`common`), games only the first user has (`first_user_unique`), and games only the second user has (`second_user_unique`). Matching is by `Game` alone, independent of `status` — a `Completed` entry for one user and a `Plan to Play` entry for the other still count as `common`. Each row exposes the game's identity plus each user's `score` and `status` independently, `null` for whichever user doesn't have the game.
_Avoid_: diff, overlap, sync

**Translation Suggestion**:
A user-submitted proposal for a new Polish value of a single translatable field (`title_pl` or `summary_pl`) on one `Game`. Always carries the full proposed text for that field, never a partial diff or patch — a typo fix and a full re-translation are the same kind of record, just with more or less textual overlap with the current value. Scoped to `Game.title`/`Game.summary` only, not `GameList.description` (which is per-user personal notes, not a translation target). One suggestion targets exactly one field; fixing the title and proposing a new summary are two separate suggestions.

Lifecycle: `pending` → `accepted` | `rejected` | `withdrawn`. The submitter can withdraw their own suggestion while pending; only an admin (`is_staff`) can accept or reject. Accepting applies the `proposed_value` verbatim to the `Game` field (no editing at accept time) and auto-rejects every other pending suggestion for that same game+field. Rejecting may carry an optional reason. A user may have at most one pending suggestion per game+field, but different users may each have their own pending suggestion for the same game+field simultaneously — the admin chooses among them.

Each suggestion snapshots the field's `current_value` at the moment it was submitted, alongside `proposed_value`. This keeps the before→after accurate for every row permanently, even after later suggestions change the field again.

The Translation Suggestion record IS the history: every row (pending, accepted, rejected, withdrawn) is kept permanently and visible to any authenticated user, alongside who submitted it, who reviewed it, and when. This does not cover direct edits to `title_pl`/`summary_pl` made outside this flow (e.g. straight in Django admin) — those are untracked.
_Avoid_: translation request, translation patch, correction

**Report**:
A user's flag that a specific piece of another user's content — their avatar, their username, a `GameReview`, a `TranslationSuggestion`, a `GameList` note, or a `Collection`/`CollectionItem` note — violates the rules. Always snapshots the offending text at submission time (`reported_value`), since the live content is mutable and may be edited or already gone by the time an admin reviews it. Avatar reports carry no `reported_value` (there's no text to snapshot) — the admin judges from the live gravatar and the reporter's free-text reason. Lifecycle: `pending` → `accepted` | `rejected`, decided only by an admin (`is_staff`). A user may have at most one pending report per target; different users may each report the same target independently. Pending Reports about the same target are one decision: accepting or rejecting one of them closes them all with the same outcome. Visible only to admins and the reporter who filed it — never to the reported user.
_Avoid_: complaint, flag (as a noun), ticket

**Warning**:
One strike issued automatically whenever a **Report** is accepted, with one exception: a Report closed together with another Report about the same target (by accepting that Report, or by **Direct moderation**), or one filed before the target was last moderated, does not issue its own Warning — a target is warned once per moderation event, not once per Report naming it. Links back to the **Report** that caused it, so a user's moderation history is fully reconstructable. A **User** accumulating 3 **Warnings** is automatically **Banned**; this is a mechanical side effect of the 3rd Warning being created, not a separate admin decision. Implemented as the `ModerationWarning` model — not `Warning`, to avoid shadowing the Python builtin exception class of that name.
_Avoid_: strike, violation, infraction

**Banned** (`User.is_banned`):
A permanent (no un-ban in this feature's scope) state, reached either automatically at the 3rd **Warning** or set directly by an admin via a standalone ban action, independent of Warning count. Every ban, automatic or admin-direct, records `banned_by`, `banned_at`, and a `ban_reason`, so a banned account's record always answers who and why regardless of trigger. Can never be applied to a **User** who `is_staff`. A Banned user is functionally unrestricted — they can still write reviews, notes, translation suggestions, collections, everything — the ban has no effect on write permissions. Its only effect is on read visibility: every other user (not the Banned user themself, not an admin) sees the moderation placeholder in place of that user's text, avatar, and username, everywhere, regardless of whether any individual piece of content was ever reported.
_Avoid_: suspended, deactivated, blocked (this is unrelated to `is_active`, which gates login and is untouched by banning)

**Direct moderation**:
An admin-only fast lane that performs the same effect as accepting a **Report** (flag the target as **Moderated content**, issue exactly one **Warning**) without first waiting for a Report to be filed and reviewed through the normal queue. Implemented as a `Report` created and accepted in the same transaction, with `reported_by` set to the acting admin and `source=admin_direct`. Any other still-`pending` Reports already filed against that exact same target are resolved as `accepted` alongside it, attributed to the same admin, but do not themselves issue an additional Warning. Can never target a **User** who `is_staff`.
_Avoid_: instant moderation, admin override, force-accept

**Report source** (`Report.source`):
Distinguishes how a **Report** came to exist: `user_submitted` (default — filed by an ordinary User through the normal flow) vs `admin_direct` (created and immediately accepted by an admin themself, via **Direct moderation**).

**Moderated content** (`is_moderated`):
A per-object flag (on `GameReview`, `GameList`, `Collection`, `CollectionItem`, `TranslationSuggestion`) or per-field flag on `User` (`has_moderated_avatar`, `has_moderated_username`), set permanently when that specific object's **Report** is accepted. Never auto-clears, even if the owner edits the content afterward. Masking is enforced only at the serializer: the live field is never overwritten or deleted, so "moderated" and "banned" are read-time visibility rules, not data mutations. The moderated owner and any admin always see the real value; everyone else sees the shared placeholder text. `has_moderated_avatar` is the one exception — once set, the avatar is hidden from literally everyone, including its owner, because avatar reports exist specifically for illegal-content cases.
_Avoid_: deleted, removed, hidden (as a synonym for the flag itself — "hidden" describes the visibility effect, not the mechanism)

**Score** (`GameList.score`):
The owner's own 1-10 number for a game, set per `GameList` entry. Optional: an entry can exist with no Score (a `Plan to Play` game, say), and an unscored entry means "no opinion yet" — never "0" and never "the lowest score". Independent of **Recommendation**. Distinct from a game's **average score**, the community-wide mean of every user's Score for it, which drives the game's rank in the catalogue; a user's own list is ordered by that user's Score, not by the community's.
_Avoid_: rating, grade (for the per-entry number); rank (that is the community position derived from the average score)

**Added** (`GameList.created_at`):
The moment a game joined the user's list. Fixed at creation and never changed by later edits to the entry (score, status, notes). Distinct from **Last modified** (`GameList.last_modified_at`), the moment the entry was last saved, which moves on every edit. A list can be ordered by either: **Added** answers "what did I put on my list recently", **Last modified** answers "what did I touch recently".
_Avoid_: updated, created (as user-facing wording), recently played (neither says anything about play activity)

**Not planned** (`GameList.status = "NP"`):
A `GameList` entry for a game the user has added to their list — most often via **Title Import** — but does not intend to ever play. Distinct from `Plan to play` (not yet played, but the user does intend to) and `Dropped` (started playing, then abandoned). The point of adding it at all, rather than leaving the game off the list, is to record that the user has or recognizes the game without claiming any intent to play it. A general status like every other `GameList.status` value: assignable and re-settable on any entry via the normal create/update flow, with `Score` remaining optional and, if set, still counted toward the game's `average score` — see [ADR-0020](docs/adr/0020-not-planned-games-count-toward-gamestats.md).
_Avoid_: ignored, skipped, backlog (backlog implies eventual intent to play — that's `Plan to play`)

**Recommendation** (`GameReview.recommendation`):
A mandatory field on every `GameReview`: one of `Recommended`, `Not Recommended`, or `Undecided`, always chosen explicitly by the reviewer. `Undecided` is a genuine opinion ("I've played it and I'm on the fence"), not a placeholder for "not yet answered." Independent of `GameList.score` — a reviewer's numeric score and their Recommendation are never derived from one another, so a low score with a `Recommended` review (or the reverse) is valid. Required on every create/update; omitting it is rejected rather than silently defaulted. Unlike `review` text, it is never subject to **Moderated content** or **Banned**-author masking — it's a closed set of values with nothing to censor.
_Avoid_: rating, score, verdict (those specifically mean `GameList.score`, the reviewer's separate 1-10 number)

**Review language** (`GameReview.language`):
A mandatory field on every `GameReview`: `English` or `Polish`, the language the review text is written in, chosen explicitly by the reviewer. It labels the text only — the system does not detect or verify it against what was written. A User still has at most one `GameReview` per `Game`, so the Review language is a changeable attribute of that one review, not a way to hold parallel reviews in both languages. Readers can filter reviews by it; with no filter, reviews in every language are returned. Distinct from the UI locale (the request's active language), which drives translations of `Game` and **Lookup Model** names and is never applied to filter reviews automatically.
_Avoid_: locale, audience, translation (a review is written once in one language, never translated)

**Owner**:
The User whose write access to a resource is unconditional through the API: `GameList.user`, `GameReview.user`, `GameFollow.user`, `Collection.user`, and — since a `Friendship` row's delete already cascades to remove both reciprocal rows — either side (`user` or `friend`) of a `Friendship`. Distinct from `TranslationSuggestion.submitted_by`: a suggestion's submitter does not gain any control over the `Game` it targets, so that field keeps its own term and permission (`IsSuggestionSubmitter`) rather than being called "owner." `is_staff` is **not** part of ownership and carries no special standing in any owner-only permission check — an admin's only way to override another user's owned resource is directly in the Django admin panel, never through this API. See [ADR-0016](docs/adr/0016-owner-only-modification-no-api-admin-bypass.md). This is distinct from **Moderated content** and **Banned**: those are moderation-subsystem flags, not content edits, and have always been admin-API-mutable (via `Report.accept()`/`reject()`, and now **Direct moderation**) without conflicting with this rule.
_Avoid_: creator (implies only attribution, not control — use for `submitted_by`-style fields instead), author

**Favorite**:
A **User**'s own private bookmark on a `Collection`, belonging to that User rather than to the Collection — each User's Favorites are independent, so the Owner favoriting their Collection does not favorite it for its collaborators or viewers. Any User who can see a Collection (its Owner, a collaborator, a friend of the Owner on a FRIENDS Collection, or anyone on a PUBLIC one) can favorite it, without needing write access; each viewer sees only their own state as `is_favorite`. Nobody else can see who favorited a Collection and there is no favorite count; an **Anonymous visitor** has no Favorites. Losing sight of a Collection (removed as collaborator, visibility tightened, friendship ended) keeps the Favorite dormant until access returns; it is discarded only when the Collection or the User is erased.
_Avoid_: star, like (implies a public tally), pin, bookmark

**Identity**:
The authenticated principal as Keycloak knows it — the token's `sub` claim plus whatever other claims it carries (`nickname`, `email`, `email_verified`). Not the same thing as a `User`.
_Avoid_: token, claims (as a synonym for the concept itself — those are how an Identity is carried, not the Identity)

**User** (sharpened against Identity):
The backend's own account record. Resolved _from_ an Identity via the Keycloak authentication class — never assumed to already exist for a given Identity, always looked up or provisioned by `sub`. See [ADR-0006](docs/adr/0006-provisioning-in-authentication-class.md).

**Anonymous visitor**:
A caller with no Identity and no User at all — not merely "not logged in as anyone in particular," but absent from the request entirely. For read access, treated exactly like an authenticated stranger with no Friendship or Collaborator standing: sees `Game`/Lookup Model data, other users' `GameList`/`GameReview` entries, active `User` accounts, and PUBLIC `Collection`s (never FRIENDS or PRIVATE, since an Anonymous visitor can't hold a Friendship or be a Collaborator). Every write action, and a few read actions that are inherently personal (`GameList.compare`, Title Import, `GameFollow`, `TranslationSuggestion` browsing), still require a real User.
_Avoid_: unauthenticated user, guest (implies a distinct account type; there is none — it's simply the absence of one)

**Account erasure**:
The permanent, hard deletion of a `User` and everything it owns (`GameList`, `GameReview`, `GameFollow`, `Collection`, `Friendship`/`FriendRequest`, `Report`s filed by or against the user, `Notification`s, etc.), triggered by consuming an upstream `user.deleted` event when Keycloak deletes the underlying Identity. A deliberate exception to shadow moderation — the account and its content are actually gone, not flagged. See [ADR-0018](docs/adr/0018-account-erasure-hard-deletes-data-exception-to-shadow-moderation.md).
_Avoid_: deletion (too generic — collides with ordinary per-resource deletes), ban, deactivation (those leave the `User` row intact; this doesn't)

## Flagged ambiguities

- "lookup model" applies to `GameType` and `GameStatus` even though their primary fields are named `type` and `status` rather than `name`.
- "description" is ambiguous in casual conversation: `Game.summary` (canonical synopsis) vs. `GameList.description` (per-user personal notes). Translation Suggestions only ever target `Game.summary`.
- "description" is further overloaded by `Collection.description` and `CollectionItem.description` — a third and fourth distinct field, both reportable/moderatable, neither related to `Game.summary` or `GameList.description`.
- A `Report` targeting a `Collection` covers both `name` and `description` as one unit (one `is_moderated` flag) — the reporter's free-text reason is what tells the admin which field was actually the problem, the system doesn't track that distinction structurally.
- Reporting an already-`accepted` `TranslationSuggestion` and having that report accepted only moderates the `TranslationSuggestion` audit row — it deliberately does **not** revert `Game.title_pl`/`summary_pl` if the bad value was already copied onto the `Game`. Known gap, out of scope by choice.
