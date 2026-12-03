# Stories

Instagram Story sets for @metagroupe, made from the drawings already on the
website. The strategy and house rules are in
`.claude/skills/mtgrp-stories/SKILL.md`. Ask Claude for "this week's stories"
in this repository and it follows them.

- `plan.md`: the next four weeks
- `sets/`: one JSON file per story set (strategy + frames)
- `render.py`: `python stories/render.py --all` writes the frames to `stories/out/<set>/`
- `log.csv`: Instagram Insights for each set, so the plan can learn from them
