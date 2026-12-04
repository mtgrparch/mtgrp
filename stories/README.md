# Instagram

Stories, feed posts and reels for @metagroupe, made from the drawings, models
and images already on the website, in the website's own words. The strategy and
house rules are in `.claude/skills/mtgrp-stories/SKILL.md`; ask Claude for "next
week's pack" in this repository and it follows them.

| Path | What it is |
|---|---|
| `plan.md` | the next twelve weeks, one project a week |
| `sets/` | one JSON file per story set, feed post or reel: strategy, frames, caption, alt text, time |
| `render.py` | renders a set to `stories/out/<set>/` and checks it; `--approve` releases it |
| `publish.py` | publishes approved feed posts and reels at their time; pulls the numbers |
| `publish/` | approved feed posts and reels, waiting for their time (written by `--approve` only) |
| `voice.md` | the studio's own lines, approved lines, rejected rewrites |
| `handles.json` | Instagram handles of collaborators, by name (add them as they come) |
| `log.csv`, `log-feed.csv` | the numbers, per story set and per post |
| `media/` | photographs the studio sends (models, site) |

## The week

1. **Friday**, Claude makes next week's pack: the feed carousel, the feed plate,
   the reel (every other week) and the stories, all rendered and checked. You get
   the overview images, the captions and a short list of questions on your phone.
2. **You answer and approve** ("approve week", or changes). Nothing is released
   until every question in the pack is answered: credits, labels, facts not on the
   website. Approval runs `render.py --approve`, which refuses anything that fails
   the check.
3. **Feed posts and reels** go out by themselves at their time once the Instagram
   connection below is set up. Until then, schedule them in the Instagram app
   (new post → add the slides → caption → Advanced settings → alt text → Schedule);
   it takes about three minutes a post.
4. **Stories** arrive on your phone at their time, with the link to add. Post the
   frames, put the link sticker over the printed address. About a minute each.
   They stay manual on purpose: the API cannot add a link sticker.
5. **Monday**, the numbers from last week go into the log and the plan adjusts.

## Commands

```bash
python stories/render.py stories/sets/<set>.json          # render and check one set
python stories/render.py --all                            # everything
python stories/render.py --approve --by Joe stories/sets/<set>.json
python stories/publish.py due                             # what is approved, and when it goes
python stories/publish.py run --dry-run                   # what would be sent, nothing sent
python stories/publish.py insights                        # numbers for recent posts
```

## Publishing by itself (feed posts and reels)

Set up once, by someone with admin access to the Instagram account and to this
repository. About half an hour.

1. **The account** must be a professional account: Instagram → Settings →
   Account type and tools → Switch to professional account (Business or Creator).
2. **A Meta app**: at developers.facebook.com, create an app, add the
   Instagram product, choose *API setup with Instagram login*, add @metagroupe and
   generate a token with `instagram_business_basic`,
   `instagram_business_content_publish` and `instagram_business_manage_insights`.
   Note the Instagram user id shown next to the account.
   - That token lasts 60 days and must be refreshed. If the studio already uses
     Meta Business Suite with a Facebook Page linked to the Instagram account, a
     *system user* token from Business Settings does not expire and is the better
     choice; then also set `IG_GRAPH_HOST` to `graph.facebook.com`.
3. **In this repository** on GitHub, Settings → Secrets and variables → Actions:
   - secret `IG_ACCESS_TOKEN`: the token (never paste it anywhere else);
   - variable `IG_USER_ID`: the Instagram user id;
   - variable `CONTENT_REF`: the branch Claude pushes approved posts to;
   - variable `IG_GRAPH_HOST`: only if you used a Facebook-login token.
4. **Merge** `.github/workflows/instagram-publish.yml` into `main` (GitHub runs
   scheduled workflows only from the default branch).
5. **Test**: Actions → Instagram publish → Run workflow, with "Only print what
   would be sent" ticked. It lists what is due and checks that Instagram can fetch
   every image.

The workflow runs every quarter of an hour, publishes only what is in
`stories/publish/` and due, skips anything more than 12 hours late, and checks
the account's recent posts before publishing so nothing goes out twice. Instagram
fetches the images from this public repository at the approved commit.
