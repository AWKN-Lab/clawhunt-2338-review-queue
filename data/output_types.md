# Output types (S5-IP-026)

The personal-IP content assistant pipeline produces four output types.
Each full pipeline run creates exactly one L1 review item per type.

| Output type | Name | Version field | Sensitive flags |
|---|---|---|---|
| chapter | 章节 | version | pending sensitive-flag count carried on the item |
| program_intro | 节目介绍 | version | pending sensitive-flag count carried on the item |
| golden_quotes | 金句候选集 | version | pending sensitive-flag count carried on the item |
| clip_script | 切片脚本 | version | pending sensitive-flag count carried on the item |

Every review item carries: project ID, output type, version, pending
sensitive-flag count, prompt_version. Review level is L1 for all four.
