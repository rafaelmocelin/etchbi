import skill from '../../../deploy/etchbi-report/SKILL.md?raw'

const instructions = skill.split('# EtchBI Report\n')[1].trim()
export const SESSION_PROMPT =
  instructions.split('## Approved snapshot')[0].trim() +
  '\n\nStay in this session. My question and reporting scope follow.\n'
export const EXPORT_PROMPT =
  instructions +
  '\n\nI am requesting a portable snapshot. Use only the approved scope and destination I specify below.\n'
