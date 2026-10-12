import type { Database } from './database.types'

/* The membership details asked at /join and /setup (PRD M1, M7), in the order the forms
 * list them. Labels only: the values are the database enums, so a new institution is a
 * migration first, then a line here (institutions.test.ts checks none is missing). */

export type Level = Database['public']['Enums']['member_level']
export type Institution = Database['public']['Enums']['institution']

export const LEVELS: readonly { value: Level; label: string }[] = [
  { value: 'undergrad', label: 'Undergrad' },
  { value: 'grad', label: 'Grad' },
  { value: 'alumni', label: 'Alumni' },
]

export const INSTITUTIONS: readonly { value: Institution; label: string }[] = [
  { value: 'utsg', label: 'University of Toronto St. George' },
  { value: 'utm', label: 'University of Toronto Mississauga' },
  { value: 'utsc', label: 'University of Toronto Scarborough' },
  { value: 'tmu', label: 'Toronto Metropolitan University' },
  { value: 'york', label: 'York University' },
  { value: 'ocad', label: 'OCAD University' },
  { value: 'george_brown', label: 'George Brown College' },
  { value: 'humber', label: 'Humber College' },
  { value: 'seneca', label: 'Seneca Polytechnic' },
  { value: 'centennial', label: 'Centennial College' },
  { value: 'other', label: 'Other' },
]

export function levelLabel(level: Level): string {
  return LEVELS.find((l) => l.value === level)!.label
}

/* "Other" shows the name the person gave. */
export function institutionLabel(institution: Institution, other: string | null): string {
  if (institution === 'other') return other ?? 'Other'
  return INSTITUTIONS.find((i) => i.value === institution)!.label
}

/* What /join and /setup collect between them, as the forms hold it. */
export type Details = {
  level: Level | null
  institution: Institution | null
  institutionOther: string
  major: string
}

/* What is still missing, as the message shown under each field. Empty when complete. */
export type DetailsProblems = Partial<Record<'level' | 'institution' | 'institutionOther' | 'major', string>>

export function detailsProblems(d: Details): DetailsProblems {
  const problems: DetailsProblems = {}
  if (d.level === null) problems.level = 'Choose one.'
  if (d.institution === null) problems.institution = 'Choose your institution.'
  if (d.institution === 'other' && d.institutionOther.trim() === '') {
    problems.institutionOther = 'Enter your institution’s name.'
  }
  if (d.major.trim() === '') problems.major = 'Enter your major or program.'
  return problems
}

export function detailsComplete(d: Details): boolean {
  return Object.keys(detailsProblems(d)).length === 0
}
