# Writing in a client's own style (LinkedIn and Instagram)

Status: built on branch `desktop-linkedin-voice` (2 Jan 2027). Not released.

## What it does

- The LinkedIn employee and Meera (Instagram) learn how a client writes from the client's own past posts, show the style for correction, and save it as a skill with the client's OK.
- From then on they plan, write, check and review posts with that skill. A correction to a draft updates it.
- The method is six built-in skills (`social_skills.py`), one text for both sites. The learned style is saved under the name of the built-in "Write posts in my style" and takes its place.
- `writing_style` (`docs_writing.py`, a document tool) does the counting for any kind of text. It reads a data export, a sheet or pasted texts and measures the style. It puts results and topics beside the posts and checks drafts. It is not tied to either site.

## Why it works from the export, not from the website (read 2 Jan 2027)

| | LinkedIn | Instagram |
|---|---|---|
| Automation inside the account | [User Agreement 8.2](https://www.linkedin.com/legal/user-agreement) bans bots and unauthorized automated methods. [The help page](https://www.linkedin.com/help/linkedin/answer/a1341387) names AI agents and says the account may be restricted. | [Meta's terms](https://www.facebook.com/legal/automated_data_collection_terms) ask for written permission before automated data collection. |
| Own past posts | [Download your data](https://www.linkedin.com/help/linkedin/answer/a1339364): up to 24 hours, link valid 72 hours. No results in it. | Export your information, as JSON. No results in it. |
| Official posting API | [Share on LinkedIn](https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/share-on-linkedin) posts for a signed-in member. Reading a member's posts is [restricted to approved apps](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/posts-api). | [Professional accounts only](https://developers.facebook.com/docs/instagram-platform/overview). An app that serves other people's accounts needs App Review and Business Verification. |
| Scheduling | LinkedIn's own post box, up to about three months ahead. | In the app, professional accounts, up to 75 days ahead. |

So the client gives their export, and taps Post or Schedule themselves. Browser work stays possible when the client asks: the employee says the account risk once, and every post, comment, message or invite keeps its card as before. No setting was loosened.

## What the draft check can and cannot see

- It lists figures and names that no source has, old figures that may be out of date, and an old figure now counting something else ("5 days" turned into "5 months").
- It cannot see a made-up habit, cause or promise. The employee is told to show each such line as one to confirm. The client still has to read the draft.

## Trying it

`tests/evals/social_style/clients.py` makes two made-up clients. `try_real_model.py` lets the employee learn and write for them on the real model, with every browser, screen and network step refused.

Not tried: a real LinkedIn or Instagram export, and posting. The layouts come from the sites' help pages and known exports, so the first real export should be checked.
