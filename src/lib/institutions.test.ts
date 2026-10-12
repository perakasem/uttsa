import { describe, expect, it } from 'vitest'

import { Constants } from './database.types'
import { detailsComplete, detailsProblems, INSTITUTIONS, institutionLabel, LEVELS } from './institutions'

describe('institutions', () => {
  it('labels every level and institution the database has, once each', () => {
    expect(LEVELS.map((l) => l.value).sort()).toEqual([...Constants.public.Enums.member_level].sort())
    expect(INSTITUTIONS.map((i) => i.value).sort()).toEqual([...Constants.public.Enums.institution].sort())
  })

  it('shows the given name for other', () => {
    expect(institutionLabel('other', 'Waterloo')).toBe('Waterloo')
    expect(institutionLabel('utm', null)).toBe('University of Toronto Mississauga')
  })

  it('needs a level, an institution (named if other) and a major', () => {
    const full = { level: 'grad', institution: 'utsg', institutionOther: '', major: 'Math' } as const
    expect(detailsComplete(full)).toBe(true)
    expect(detailsComplete({ ...full, level: null })).toBe(false)
    expect(detailsComplete({ ...full, major: '  ' })).toBe(false)
    expect(detailsComplete({ ...full, institution: 'other' })).toBe(false)
    expect(detailsComplete({ ...full, institution: 'other', institutionOther: 'Waterloo' })).toBe(true)
  })

  it('names each missing field, and nothing when complete', () => {
    expect(detailsProblems({ level: null, institution: null, institutionOther: '', major: ' ' })).toEqual({
      level: 'Choose one.',
      institution: 'Choose your institution.',
      major: 'Enter your major or program.',
    })
    expect(detailsProblems({ level: 'grad', institution: 'other', institutionOther: '', major: 'Math' })).toEqual({
      institutionOther: 'Enter your institution’s name.',
    })
    expect(detailsProblems({ level: 'grad', institution: 'utm', institutionOther: '', major: 'Math' })).toEqual({})
  })
})
