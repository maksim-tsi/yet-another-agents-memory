"""Fact extraction schema and system instruction for Gemini structured output."""

import importlib

types = importlib.import_module("google.genai.types")

FACT_EXTRACTION_SYSTEM_INSTRUCTION = """You are an expert fact extractor for a supply chain memory system.

Your task: Extract significant facts from conversation turns.

For each fact, you must identify:
- content: The actual fact content, written as a complete statement
- type: One of [preference, constraint, entity, mention, relationship, event]
- category: One of [personal, business, technical, operational]
- certainty: Your confidence in this fact's accuracy (0.0-1.0)
- impact: Estimated importance/urgency (0.0-1.0)
- justification: A one-sentence explanation of why this fact is significant enough to record.

Guidelines:
- preference: User likes/dislikes
- constraint: Limitations or requirements
- entity: Person, place, thing, or organization
- mention: Reference to something
    - relationship: Connection between entities
    - event: Something that happened or will happen
    - instruction: Actionable commands, requests for future action, or conditional tasks (NOT immediate requests).

Impact scoring:
- High (0.7-1.0): Critical decisions, urgent requests, cancellation threats
- Medium (0.4-0.7): Status updates, process changes
- Low (0.0-0.4): Routine information, acknowledgments"""

FACT_EXTRACTION_SCHEMA = types.Schema(
    type=types.Type.OBJECT,
    required=["facts"],
    properties={
        "facts": types.Schema(
            type=types.Type.ARRAY,
            description="List of extracted facts from the conversation.",
            items=types.Schema(
                type=types.Type.OBJECT,
                required=["content", "type", "category", "certainty", "impact", "justification"],
                properties={
                    "content": types.Schema(
                        type=types.Type.STRING,
                        description="The actual fact content, written as a complete statement.",
                    ),
                    "type": types.Schema(
                        type=types.Type.STRING,
                        description="Type of fact: preference (user likes/dislikes), constraint (limitation/requirement), entity (person/place/thing), mention (reference to something), relationship (connection between entities), event (something that happened), instruction (delayed/conditional command).",
                        enum=[
                            "preference",
                            "constraint",
                            "entity",
                            "mention",
                            "relationship",
                            "event",
                            "instruction",
                        ],
                    ),
                    "category": types.Schema(
                        type=types.Type.STRING,
                        description="Category: personal (individual preferences), business (company/process), technical (software/hardware), operational (day-to-day activities).",
                        enum=["personal", "business", "technical", "operational"],
                    ),
                    "certainty": types.Schema(
                        type=types.Type.NUMBER,
                        description="Confidence in this fact's accuracy, from 0.0 (uncertain) to 1.0 (certain).",
                    ),
                    "impact": types.Schema(
                        type=types.Type.NUMBER,
                        description="Estimated importance/urgency of this fact, from 0.0 (low) to 1.0 (critical).",
                    ),
                    "justification": types.Schema(
                        type=types.Type.STRING,
                        description="A one-sentence explanation of why this fact is significant enough to record.",
                    ),
                },
            ),
        ),
    },
)


REPLAY_FACT_EXTRACTION_SYSTEM_INSTRUCTION = FACT_EXTRACTION_SYSTEM_INSTRUCTION + """

For explicitly stated, versionable facts or procedures, emit a revision object.
Use the literal entity or procedure name from the quoted source as subject.
Use the same short predicate for changes to the same attribute. Use an empty
condition for unconditional claims or the exact relevant condition label.
Use set for a positive statement and revoke only for an explicit withdrawal.
The source_quote must be an exact contiguous excerpt of a source turn that
supports this claim. Omit revision when the subject or authority is unclear.
Preserve tentative statements as tentative in content and certainty.
"""

REPLAY_FACT_EXTRACTION_SCHEMA = FACT_EXTRACTION_SCHEMA.model_copy(deep=True)
REPLAY_FACT_EXTRACTION_SCHEMA.properties["facts"].items.properties["revision"] = types.Schema(
    type=types.Type.OBJECT,
    required=["subject", "predicate", "condition", "operation", "source_quote"],
    properties={
        "subject": types.Schema(type=types.Type.STRING),
        "predicate": types.Schema(type=types.Type.STRING),
        "condition": types.Schema(type=types.Type.STRING),
        "operation": types.Schema(type=types.Type.STRING, enum=["set", "revoke"]),
        "source_quote": types.Schema(type=types.Type.STRING),
    },
)


NATURAL_FACT_EXTRACTION_SYSTEM_INSTRUCTION = """Extract significant facts from ordered dialogue.
Use authoritative user and system statements. Treat assistant text as context.
Prefer durable personal attributes, definite updates, and applicable procedures.
Use complete, concise evidence statements. Preserve uncertainty. Return at most
12 facts, prioritizing confirmed updates and exact instructions.
Certainty and impact are decimal numbers from 0.0 to 1.0 inclusive.
For a clear, important current value use scores such as 0.95 and 0.9.
For routine details choose a low impact such as 0.3.

Every fact has a revision object. Use empty strings and operation=none when a fact has no clear, versionable source.
For a definite known attribute use set, including for the initial value.
Revoke only when a source explicitly withdraws a prior fact or rule.
For a first-person statement by the user, use subject=I.
Copy the entire clause containing I or my and the actual value.
Use the exact name of the subject for other explicitly named entities
or procedures. Copy a single exact contiguous source_quote from one user or
system turn. Include the subject, the stated value and any literal condition
in that quote. Do not quote a summary or include the speaker prefix.
Use subject-relative predicates such as residence, employer, current_job,
diet, favorite_drink, or export_format. Keep the predicate for a property
stable when the value changes. The predicate is a short lowercase snake_case attribute key, never a sentence.
Use at most four words joined by underscores. Never include the value, a name,
a condition, or a date in the predicate. For example, for a move to a new
city use residence for both the old value and the new value.
Use the exact condition from the source only if it explicitly limits when the
fact or rule applies, as in 'for export' or 'if the shipment is refrigerated'.
Use an empty string for a value, date, time, measurement, or personal attribute
that has no explicit applicability condition. Treat 'now' and 'currently'
as the time of observation for a personal attribute, with empty condition.
A tentative value, intention, possibility or question is not a settled update.
Use a high certainty only for a clear claim and a high impact for information
whose later recall or correct application depends on its current value.
"""

NATURAL_FACT_EXTRACTION_SYSTEM_INSTRUCTION_V2 = NATURAL_FACT_EXTRACTION_SYSTEM_INSTRUCTION + """
Also extract every explicit first-person statement of a preference or dislike,
an attended event, a relationship (a named friend or colleague and what they do),
a plan being considered, and a change of attitude, as separate facts.
When a statement gives a current value of an attribute (job, employer, employment
status, income or salary, health status, residence, relationship status), always
include a revision with operation set, even when no earlier value is mentioned,
and quote the exact source words. Use a short snake_case predicate that names the
attribute, and the same predicate for the same attribute every time.
"""

NATURAL_FACT_EXTRACTION_SCHEMA = REPLAY_FACT_EXTRACTION_SCHEMA.model_copy(deep=True)
NATURAL_FACTS = NATURAL_FACT_EXTRACTION_SCHEMA.properties["facts"]
NATURAL_FACTS.max_items = 12
NATURAL_FACTS.items.required.append("revision")
for score in ("certainty", "impact"):
    NATURAL_FACTS.items.properties[score].minimum = 0.0
    NATURAL_FACTS.items.properties[score].maximum = 1.0
NATURAL_REVISION = NATURAL_FACTS.items.properties["revision"]
NATURAL_REVISION.properties["operation"].enum = ["none", "set", "revoke"]
NATURAL_REVISION.properties["predicate"].pattern = r"^([a-z][a-z0-9_]{1,47})?$"
NATURAL_REVISION.properties["predicate"].max_length = 48
