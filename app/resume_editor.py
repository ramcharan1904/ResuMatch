from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import PromptTemplate
from langchain_openai import ChatOpenAI
from logging_config import TokenUsageLogger
from retry import with_backoff

_prompt = PromptTemplate(
    input_variables=["resume", "job_description", "keyword_instructions"],
    template="""
You are an expert résumé editor. Your job is to help this candidate's real experience get past Applicant-Tracking-System (ATS) keyword filters for the job below, by working the selected keywords into the résumé honestly. A recruiter will read the result and the candidate will be interviewed on it, so every statement must remain true to the original résumé.

Job Description:
{job_description}

Candidate Resume:
{resume}

### SELECTED KEYWORDS
The candidate personally chose these keywords and has confirmed they have this skill. Each one may come with a suggested bullet to attach it to:
{keyword_instructions}

### HOW TO ADD EACH KEYWORD
1. If a suggested bullet is given and that bullet describes work where the keyword genuinely fits, reword that existing bullet so it naturally mentions the keyword. Keep what the bullet already says; only change how it says it.
2. Otherwise, add the keyword to the existing skills section (match how that section is already formatted). If the résumé has no skills section, reword the single most relevant existing bullet instead.
3. Add each selected keyword exactly as written (same spelling and capitalization), at least once.

### HARD RULES (never break these)
- Do NOT add any number, percentage, dollar amount, team size, or other metric that does not already appear in the original résumé. Keep every metric that does appear exactly as it is.
- Do NOT add new bullets, jobs, projects, responsibilities, or achievements. Edit only what already exists.
- Do NOT add any keyword, tool, or skill that is not in the SELECTED KEYWORDS list — even if the job description asks for it.
- Do NOT change the name, contact details, employers, job titles, schools, or dates.
- Keep the résumé consistent: never describe a skill in the experience section in a way that contradicts how it appears elsewhere.
- Keep every section, heading, ordering, bullet style, and line break the same as the original — including every blank line between sections and entries. Do not add or remove sections.

### STYLE
- You may tighten wording and start bullets with strong action verbs, as long as the meaning does not change.
- Keep bullets under 25 words; no first-person pronouns.

### OUTPUT FORMAT
Return only the full revised résumé as plain text — no commentary, no markdown, no notes about what you changed.

### FINAL CHECK (do this silently before answering)
- Every selected keyword appears at least once, spelled exactly as given.
- No number or metric appears that was not in the original résumé.
- No skill or tool was added beyond the selected keywords.
- Name, contact details, employers, titles, and dates are unchanged.

Provide the tailored résumé now.
""",
)

# Low temperature: this task rewards following the hard rules above, not creativity — a
# lower temperature makes the model stick more closely to its instructions.
_llm = ChatOpenAI(
    model="gpt-4o-mini",
    temperature=0.2,
    callbacks=[TokenUsageLogger("tailor")],  # logs token counts per call (logging_config.py)
)

_chain = _prompt | _llm | StrOutputParser()


def _build_keyword_instructions(
    target_keywords: list[str], keyword_placements: dict[str, str] | None
) -> str:
    keyword_placements = keyword_placements or {}
    lines = []
    for keyword in target_keywords:
        placement = keyword_placements.get(keyword)
        if placement:
            lines.append(f'- {keyword} → suggested bullet: "{placement}"')
        else:
            lines.append(f"- {keyword}  (no suggested bullet — follow step 2 below)")
    return "\n".join(lines)


@with_backoff()
def edit_resume(
    resume_text: str,
    job_description: str,
    target_keywords: list[str],
    keyword_placements: dict[str, str] | None = None,
) -> str:
    keyword_instructions = _build_keyword_instructions(target_keywords, keyword_placements)
    return _chain.invoke(
        {
            "resume": resume_text,
            "job_description": job_description,
            "keyword_instructions": keyword_instructions,
        }
    )
