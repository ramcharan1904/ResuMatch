# What the API sends to each screen

This is the agreement between the backend and the React screens for ResuMatch v2. If a field isn't
here, the screen shouldn't expect it. The example is test pair 2 (Maya Torres, backend job).

## Decisions behind this

1. Every resume line gets an ID when it is read, and keeps it until the download.
2. Picking a skill means "I have this". The app asks no extra questions.
3. A picked skill always goes on the skills line. It also goes into a bullet only when that
   bullet's own words prove it.
4. The user can keep, edit or undo every change.
5. Match score = average of keyword coverage and experience match. Overall fit is shown separately
   and never affects the match score.

## Which screen uses what

| Screen | What it shows | Comes from |
|---|---|---|
| Upload | Clear message when a file or job post can't be read | Error `code` |
| Report | Match score and two bars | `score.match`, `score.keyword_coverage`, `score.experience_match` |
| Report | Overall fit, shown apart from the score | `score.overall_fit` |
| Report | Skills on the resume and missing | `skills[].status`, `skills[].priority` |
| Report | Years, degrees and certificates to check yourself | `qualifications` |
| Top bar | Job title and company | `job.title`, `job.company` (hidden when empty) |
| Tailor | Job post with highlights | `job.text`, `skills[].job_words` |
| Tailor | "Fits in: Northgate Health, bullet 3" | `skills[].fits_in` (hidden when empty) |
| Tailor | Estimated score | `weight`, `credit` and `credit_if_picked` on each skill |
| Review | Resume with changes highlighted | `resume.lines`, `changes` |
| Review | What happened to each picked skill | `results` |
| Review | Keep, Edit, Undo | `POST /api/changes` |
| Review | Before and after score | `score_before`, `score_after` |

## 1. `POST /api/analyze`

**Send:** the resume file, plus pasted job text or a link. Same as today. Pasted text is used first
when both are given.

**Get back:**

```json
{
  "session_id": "1f9e2a7c",
  "job": {
    "title": "Backend Engineer",
    "company": "Harbor Lane Software",
    "text": "You'll join a six-person team...",
    "source": "pasted"
  },
  "resume": {
    "file_name": "pair2_backend_resume.pdf",
    "lines": [
      {"id": "L1", "section": "top", "kind": "text", "text": "Maya Torres"},
      {"id": "L10", "section": "experience", "kind": "bullet", "text": "Helped the platform team set up GitHub Actions so that tests run on every pull request"},
      {"id": "L16", "section": "skills", "kind": "text", "text": "Tools: Node.js, Postgres, MongoDB, Git, GitHub Actions"}
    ]
  },
  "skills": [
    {
      "id": "S3",
      "label": "PostgreSQL",
      "any_of": ["PostgreSQL"],
      "priority": "required",
      "job_words": ["PostgreSQL"],
      "status": "in_work",
      "found": {"line_id": "L9", "words": "Postgres"},
      "fits_in": null,
      "weight": 2,
      "credit": 1,
      "credit_if_picked": 1
    },
    {
      "id": "S5",
      "label": "AWS, GCP or Azure",
      "any_of": ["AWS", "GCP", "Azure"],
      "priority": "required",
      "job_words": ["AWS", "GCP", "Azure"],
      "status": "missing",
      "found": null,
      "fits_in": null,
      "weight": 2,
      "credit": 0,
      "credit_if_picked": 0.5
    },
    {
      "id": "S6",
      "label": "CI/CD",
      "any_of": ["CI/CD"],
      "priority": "required",
      "job_words": ["CI/CD"],
      "status": "missing",
      "found": null,
      "fits_in": {"line_id": "L10", "label": "Northgate Health, bullet 3", "proof": "GitHub Actions so that tests run on every pull request"},
      "weight": 2,
      "credit": 0,
      "credit_if_picked": 1
    }
  ],
  "qualifications": ["3+ years building backend services"],
  "score": {"match": 16, "keyword_coverage": 19, "experience_match": 12, "overall_fit": 78},
  "notice": null
}
```

- `status` is `in_work` (experience or projects), `listed` (anywhere else) or `missing`.
- `fits_in` is filled only when code confirms that the `proof` words are really in that bullet.
- `notice` is a message to show without stopping, such as "We couldn't read that link, so we used
  the text you pasted."

**Estimated score on Tailor.** The screen can work this out without calling the API:

`100 x (sum of weight x credit) / (sum of weight)`, using `credit_if_picked` for each ticked skill.

For Maya, the weights add up to 16 and she has 2.5 points, so she starts at 16%. Ticking CI/CD adds
2 points (28%). Ticking Docker adds another 0.5 (31%).

## 2. `POST /api/tailor`

**Send:** the skills the user picked. `name` says which one when a skill has several options.

```json
{
  "session_id": "1f9e2a7c",
  "picks": [{"skill_id": "S6", "name": "CI/CD"}, {"skill_id": "S7", "name": "Docker"}]
}
```

**Get back:**

```json
{
  "changes": [
    {
      "id": "C1",
      "kind": "bullet",
      "line_id": "L10",
      "skill_ids": ["S6"],
      "before": "Helped the platform team set up GitHub Actions so that tests run on every pull request",
      "after": "Helped the platform team set up CI/CD with GitHub Actions so that tests run on every pull request",
      "proof": "GitHub Actions so that tests run on every pull request",
      "state": "kept",
      "warnings": []
    },
    {"id": "C2", "kind": "skills_line", "line_id": "L16", "skill_ids": ["S6"], "added": "CI/CD", "state": "kept", "warnings": []},
    {"id": "C3", "kind": "skills_line", "line_id": "L16", "skill_ids": ["S7"], "added": "Docker", "state": "kept", "warnings": []}
  ],
  "results": [
    {"skill_id": "S6", "name": "CI/CD", "outcome": "bullet_and_skills_line", "reason": null},
    {"skill_id": "S7", "name": "Docker", "outcome": "skills_line", "reason": "No bullet shows this skill"}
  ],
  "score_before": {"match": 16, "keyword_coverage": 19, "experience_match": 12},
  "score_after": {"match": 31, "keyword_coverage": 38, "experience_match": 25}
}
```

- Every pick appears in `results`, so the app can't say "success" when a skill was skipped.
- `outcome` is `bullet_and_skills_line`, `skills_line` or `not_added`.
- Each skill added to the skills line is its own change, so the user can undo one and keep another.
- If the resume has no skills section, a new "Skills" section is added at the end.

## 3. `POST /api/changes` (new)

Used by Keep, Edit and Undo on Review.

**Send:**

```json
{"session_id": "1f9e2a7c", "change_id": "C1", "action": "edit", "text": "Set up CI/CD with GitHub Actions"}
```

`action` is `keep`, `undo` or `edit`. `text` is needed only for `edit`.

**Get back:** the updated `changes` list and `score_after`, in the same shape as above. If the user's
own edit adds a new number or tool, `warnings` says so. It never blocks them.

## 4. `POST /api/export`

**Send:** `{"session_id": "1f9e2a7c"}`

**Get back:** the Word file, with undone changes left out.

Before sending the file, code checks that every original line is still in it, apart from the changes
the user kept. If a line is missing, the app returns `lines_missing` instead of a broken resume.

## When something goes wrong

Every error has the same shape. The screen shows `detail` as it is, and uses `code` to decide what to
do next.

```json
{"code": "job_not_readable", "detail": "We couldn't read that link. Please paste the job description.", "request_id": "a1b2c3d4"}
```

| Code | When | What the screen does |
|---|---|---|
| `job_not_readable` | The link gave no job post | Open the paste box |
| `no_skills_found` | The post has no real skills in it | Open the paste box |
| `resume_not_readable` | Damaged or scanned file | Ask for another file |
| `file_too_large` | Over 5 MB | Ask for a smaller file |
| `session_expired` | More than an hour old, or the server restarted | Go back to upload |
| `daily_limit` | The day's AI budget is used up | Say to come back tomorrow |
| `ai_unavailable` | OpenAI failed or took too long | Offer Try again |
| `lines_missing` | The final check found a lost line | Say it's our problem and show the error ref |

## Not in this version

Accounts, the ATS check tile, PDF download and saved resumes. The screens hide these.
