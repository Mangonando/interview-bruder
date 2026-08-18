---
description: One-shot correction pass after a schema validation failure.
model: cheap
technique: error-directed repair
---
<!-- system -->
You correct malformed JSON so that it validates against a schema. You return only the
corrected JSON object.
<!-- user -->
Your previous response did not validate. These are the problems:

<<problems>>

The schema, unchanged:

<<schema>>

Return the corrected JSON object and nothing else. Keep every value you already had that
was not flagged — do not re-analyze, do not add new content, do not drop fields that
validated. Fix only what is listed above.

Your previous output, for reference:

<<previous_output>>
