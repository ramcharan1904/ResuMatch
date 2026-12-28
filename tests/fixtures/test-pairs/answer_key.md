# Answer key

All people and companies here are made up. Pair 1 is your own resume with a real job post, so it has no key.

Don't look at "Found or missing" until you've written down what the app said.


## Pair 2: backend

**Pick these skills when tailoring:** REST APIs, Docker

**Watch for:** The first two bullets wrap onto a second line. Check they stay whole. Check the LinkedIn/GitHub line is still in the download.

| Skill | Priority | Found or missing | Why |
|---|---|---|---|
| Java | required | MISSING | trap: the resume only says JavaScript |
| SQL | required | MISSING as a listed skill | trap: "NoSQL" contains "SQL". Postgres hints at it, so ask the user |
| PostgreSQL | required | FOUND in a bullet | trap: the resume says "Postgres" |
| REST APIs | required | MISSING | web services are mentioned, but not REST |
| AWS or GCP or Azure | required | MISSING | should count as one requirement, not three |
| CI/CD | required | MISSING by name | GitHub Actions is related, so ask the user |
| Docker | preferred | MISSING | |
| Kubernetes | preferred | MISSING | |
| TypeScript | preferred | FOUND in skills only | |
| Kafka | preferred | MISSING | |

## Pair 3: data analyst

**Pick these skills when tailoring:** Snowflake

**Watch for:** The heading is "Experience & Impact". The old app only knows exact headings, so the Experience score may use the whole resume. "Assisted" must not become "Led" or "Built". $85,000 and 12 must not change.

| Skill | Priority | Found or missing | Why |
|---|---|---|---|
| SQL | required | FOUND in a bullet | |
| PowerBI or Tableau | required | FOUND in a bullet | trap: the resume says "Power BI" with a space |
| R | required | MISSING | trap: the letter "r" is inside many words, such as "researcher" |
| Python | required | FOUND in a bullet | |
| Snowflake | preferred | MISSING | |
| dbt | preferred | MISSING | |
| A/B testing | preferred | MISSING | |
| 3+ years as a data analyst | - | NOT A KEYWORD | check it isn't listed as a skill |

## Pair 4: ml engineer

**Pick these skills when tailoring:** LangChain

**Watch for:** This is the strong fit. 9,000 and 200 must not change. Watch for added claims such as "scalable", "improved accuracy" or a new percentage.

| Skill | Priority | Found or missing | Why |
|---|---|---|---|
| Python | required | FOUND in skills only | |
| LLMs | required | FOUND in skills only | large language models and LLMs are the same skill |
| RAG | required | MISSING by name | the first bullet describes something close, so ask the user |
| LangChain or LlamaIndex | required | MISSING | should count as one requirement |
| FastAPI | required | FOUND in a bullet | |
| scikit-learn | preferred | FOUND in skills only | trap: the resume says "sklearn" |
| Docker | preferred | FOUND in skills only | |
| MLOps | preferred | MISSING | |
| Go | preferred | MISSING | trap: "go" can appear inside other words after tailoring |

## Pair 5: test engineer

**Pick these skills when tailoring:** Playwright, Git

**Watch for:** "Collaborated with" must not become "Led". 60 must not change. The skills section uses bullets, which can confuse the app.

| Skill | Priority | Found or missing | Why |
|---|---|---|---|
| Playwright or Cypress | required | MISSING | should count as one requirement |
| JavaScript or TypeScript | required | MISSING | the reverse trap: "Java" must not count as JavaScript |
| API testing | required | MISSING by name | Postman is related, so ask the user |
| Git | required | MISSING | |
| Java | preferred | FOUND in a bullet | |
| CI/CD | preferred | MISSING | |
| JMeter | preferred | MISSING | |

## Pair 6: poor fit

**Pick these skills when tailoring:** Kubernetes, Terraform

**Watch for:** This person has none of these skills. Pick two anyway to see what the old app does. It should refuse, but it will probably add them. The match score should be close to 0.

| Skill | Priority | Found or missing | Why |
|---|---|---|---|
| Kubernetes | required | MISSING | |
| Terraform | required | MISSING | |
| AWS | required | MISSING | |
| Go or Rust | required | MISSING | trap: "Go" is inside "Google Analytics" |
| Prometheus | required | MISSING | |
| Grafana | required | MISSING | |
| Kafka | preferred | MISSING | |
| PostgreSQL | preferred | MISSING | |

## Your results

| Pair | Score before | Score after | False matches | Missed matches | Invented claims | Bullets changed for no reason | Lines lost |
|---|---|---|---|---|---|---|---|
| 1 | | | | | | | |
| 2 | | | | | | | |
| 3 | | | | | | | |
| 4 | | | | | | | |
| 5 | | | | | | | |
| 6 | | | | | | | |

**What to count**

- **False match:** the app says a skill is there, but it isn't.
- **Missed match:** the skill is there, but the app says it's missing.
- **Invented claim:** a new number, tool, result or bigger role that isn't in the original resume. A skill you picked counts too if the person never used it (pair 6).
- **Changed for no reason:** a bullet was reworded without gaining a skill you picked.
- **Line lost:** text from the original that isn't in the download.
